#!/usr/bin/env python3
"""Readings, scoring and history for the gold risk monitor.

Seven indicators in five dimensions are fetched by script and scored 0-100 on the
rulers in assets/indicators.json. Scoring, history format and row checks are shared
with monitor-ai-capex; percentiles use the shared definition in index_valuation.
A failed source repeats its last reading and is marked; nothing is ever estimated.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote
from zoneinfo import ZoneInfo

SKILL_DIR = Path(__file__).resolve().parents[1]
for _skill in ("market-data-router", "monitor-ai-capex"):
    _scripts = str(SKILL_DIR.parent / _skill / "scripts")
    if _scripts not in sys.path:
        sys.path.insert(0, _scripts)
import ai_capex as ac  # noqa: E402
import cache_paths  # noqa: E402
import index_valuation as iv  # noqa: E402

INDICATORS = SKILL_DIR / "assets" / "indicators.json"
DEFAULT_CACHE = cache_paths.cache_root() / "gold" / "readings.json"
INTERVAL_DAYS = 7
ZONES = ((80, "danger"), (60, "alert"), (30, "watch"), (0, "calm"))
NOT_DUE = ac.NOT_DUE
PRICE = "gold_close"  # stored with every run for context, never scored
MONTH_CODES = "FGHJKMNQUVXZ"
NEW_YORK = ZoneInfo("America/New_York")
CLOSE_HOUR = 17  # COMEX ends its session at 17:00 New York time

TREASURY = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates"
CFTC_API = "https://publicreporting.cftc.gov/resource/72hh-3qpy.json"
CFTC_PAGE = "https://publicreporting.cftc.gov/d/72hh-3qpy"

Row = dict[str, Any]
Points = dict[date, float]

# Words of trading advice, kept out of everything the website is built from. The softer
# half also describes what funds do, so it is allowed right after naming the holder.
ADVICE = re.compile(r"止损|止盈|清仓|满仓|空仓|抄底|期权|行权价|看涨|看跌|建议(?:买|卖|加|减|清|持|做)"
                    r"|(?<!持)仓位|减仓|加仓|建仓|平仓|做多|做空")
HOLDERS = re.compile(r"(?<![跟随学])(?:对冲基金|投机资金|央行)(?:的|在|正在|已经|继续|大幅|小幅|净)*(?:仓位|减仓|加仓|建仓|平仓|做多|做空)")


def advice_in(text: str) -> str | None:
    """The first word of trading advice; a filter for slips, not a proof that there is none."""
    found = ADVICE.search(HOLDERS.sub("", text))
    return found[0] if found else None


# ------------------------------------------------------------------- sources

def http_get(url: str, params: dict[str, str], missing_ok: bool = False) -> Any:
    """The response; with ``missing_ok`` a 404 gives None instead of an error."""
    import requests

    for attempt in range(3):
        try:
            response = requests.get(url, params=params, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
            if missing_ok and response.status_code == 404:
                return None
            response.raise_for_status()
            return response
        except requests.RequestException:
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    return None


def parse_treasury(text: str, column: str) -> Points:
    rows = csv.DictReader(io.StringIO(text))
    if column not in (rows.fieldnames or []):
        raise ValueError(f"财政部 CSV 里没有 {column} 这一列")
    return {datetime.strptime(r["Date"], "%m/%d/%Y").date(): float(r[column]) for r in rows if (r[column] or "").strip()}


def treasury_year(kind: str, column: str, year: int) -> Points:
    """One calendar year; empty in early January, before the new year has a file."""
    response = http_get(f"{TREASURY}/daily-treasury-rates.csv/{year}/all",
                        {"type": kind, "field_tdr_date_value": str(year), "_format": "csv"}, missing_ok=True)
    return {} if response is None else parse_treasury(response.text, column)


def treasury_page(kind: str, day: date) -> str:
    return f"{TREASURY}/TextView?type={kind}&field_tdr_date_value={day.year}"


def contracts(root: str, months: str, day: date, count: int) -> list[tuple[str, date]]:
    """The next actively traded contracts whose delivery month has not begun: (symbol, first of month)."""
    found = []
    year, month = day.year, day.month
    while len(found) < count:
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        code = MONTH_CODES[month - 1]
        if code in months:
            found.append((f"{root}{code}{year % 100:02d}.CMX", date(year, month, 1)))
    return found


def finished(day: date, now: datetime) -> bool:
    """A bar dated today may still be trading; the evening session is already dated tomorrow."""
    return day < now.date() or (day == now.date() and now.hour >= CLOSE_HOUR)


class Feeds:
    """Raw series up to ``today``. Each source is asked once; a failure is remembered."""

    def __init__(self, today: date, now: datetime | None = None) -> None:
        self.today = today
        self.now = now or datetime.now(NEW_YORK)
        self._seen: dict[tuple, Any] = {}

    def _once(self, key: tuple, load: Callable[[], Points]) -> Points:
        if key not in self._seen:
            try:
                points = {d: v for d, v in sorted(load().items()) if d <= self.today}
                self._seen[key] = points or ValueError(f"{key[-1]} 没有返回数据")
            except Exception as exc:  # any source may fail in its own way; the others go on
                self._seen[key] = exc
        if isinstance(self._seen[key], Exception):
            raise self._seen[key]
        return self._seen[key]

    def treasury(self, kind: str, column: str) -> Points:
        years = sorted({(self.today - timedelta(days=60)).year, self.today.year})
        return self._once((kind, column), lambda: {
            d: v for year in years for d, v in treasury_year(kind, column, year).items()})

    def cot(self, contract: str, years: int) -> dict[date, tuple[int, int, int]]:
        """Report day -> (open interest, Managed Money long, short)."""
        def load() -> Any:
            start = self.today - timedelta(days=366 * years + 60)
            fields = ("open_interest_all", "m_money_positions_long_all", "m_money_positions_short_all")
            rows = http_get(CFTC_API, {
                "$select": ",".join(("report_date_as_yyyy_mm_dd", *fields)), "$limit": "5000",
                "$where": f"cftc_contract_market_code='{contract}' and report_date_as_yyyy_mm_dd>='{start}'"}).json()
            return {date.fromisoformat(r["report_date_as_yyyy_mm_dd"][:10]): tuple(int(r[f]) for f in fields) for r in rows}
        return self._once(("cot", contract), load)

    def closes(self, symbol: str, days: int) -> Points:
        def load() -> Points:
            import yfinance as yf

            history = yf.Ticker(symbol).history(start=(self.today - timedelta(days=days)).isoformat(),
                                                end=(self.today + timedelta(days=1)).isoformat(), auto_adjust=False)
            if history.empty:
                raise ValueError(f"Yahoo 没有返回 {symbol} 的收盘价")
            return {stamp.date(): round(float(value), 4) for stamp, value in history["Close"].dropna().items()
                    if finished(stamp.date(), self.now)}
        return self._once((days, symbol), load)

    def index_closes(self, code: str) -> Points:
        def load() -> Points:
            path = cache_paths.index_close_path(code)
            if not path.is_file():
                raise ValueError(f"缺少 {path}，请先运行 index_closes.py fetch --code {code}")
            import index_closes  # needs pandas, like the Yahoo path

            status = index_closes.load_status().get(code, {})
            if status.get("status") == "stale":
                raise ValueError(f"共享缓存最近一次更新 {code} 失败：{status.get('reason', '原因未记录')}")
            with path.open(encoding="utf-8", newline="") as handle:
                return {date.fromisoformat(r["date"]): float(r["close"]) for r in csv.DictReader(handle)}
        return self._once(("index", code), load)


# ------------------------------------------------------------------ readings

def yahoo_page(symbol: str) -> str:
    return f"https://finance.yahoo.com/quote/{quote(symbol)}/history/"


def at_or_before(points: Points, day: date, slack: int) -> date:
    """Latest date with data on or before ``day``, at most ``slack`` days earlier."""
    found = max((d for d in points if d <= day), default=None)
    if found is None or (day - found).days > slack:
        raise ValueError(f"{day} 前 {slack} 天内没有数据")
    return found


def shared_days(*series: Points) -> list[date]:
    days = sorted(set.intersection(*(set(s) for s in series)))
    if not days:
        raise ValueError("几个序列没有共同的日期")
    return days


def percentile(points: Points, years: int) -> tuple[date, float]:
    """Latest day and its trailing percentile; a history shorter than the window is refused."""
    days = sorted(points)
    ranked = iv.windowed_percentile(points[days[-1]], iv.Series(days, [points[d] for d in days]), days[-1], years)
    if ranked is None or ranked.truncated:
        raise ValueError(f"历史不足 {years} 年，不能算分位")
    return days[-1], ranked.percentile


def reading(value: float, asof: date, source: str, url: str, **also: str) -> Row:
    """``also`` names further pages the value was computed from: title=url."""
    row = {"value": round(value, 2) + 0.0, "asof": asof.isoformat(), "source": source.replace("-", "−"), "url": url}
    return {**row, "also": [{"title": k, "url": v} for k, v in also.items()]} if also else row


def read_real_yield(feeds: Feeds, column: str) -> Row:
    points = feeds.treasury("daily_treasury_real_yield_curve", column)
    last = max(points)
    return reading(points[last], last, "美国财政部每日实际收益率，10 年期", treasury_page("daily_treasury_real_yield_curve", last))


def read_real_yield_30d(feeds: Feeds, column: str, days: int) -> Row:
    points = feeds.treasury("daily_treasury_real_yield_curve", column)
    last = max(points)
    base = at_or_before(points, last - timedelta(days=days), 7)
    return reading((points[last] - points[base]) * 100, last,
                   f"美国财政部：{base.month} 月 {base.day} 日 {points[base]:.2f}%，{last.month} 月 {last.day} 日 {points[last]:.2f}%",
                   treasury_page("daily_treasury_real_yield_curve", last))


def read_mm_net_pct(feeds: Feeds, contract: str, years: int) -> Row:
    raw = feeds.cot(contract, years)
    last, rank = percentile({d: (long - short) / total * 100 for d, (total, long, short) in raw.items()}, years)
    total, long, short = raw[last]
    return reading(rank, last, f"CFTC 持仓报告：净多 {long - short:,} 手，占总持仓 {(long - short) / total * 100:.1f}%", CFTC_PAGE)


def read_gold_silver(feeds: Feeds, gold: str, silver: str) -> Row:
    a, b = feeds.closes(gold, 30), feeds.closes(silver, 30)
    last = shared_days(a, b)[-1]
    return reading(a[last] / b[last], last, f"Yahoo 收盘：黄金 {a[last]:,.1f} 美元，白银 {b[last]:.2f} 美元", yahoo_page(silver),
                   金价=yahoo_page(gold))


def read_silver_lead(feeds: Feeds, sessions: int, gold_contracts: list[str], silver_contracts: list[str]) -> Row:
    (g, _), (s, _) = (contracts(*spec, feeds.today, 1)[0] for spec in (gold_contracts, silver_contracts))
    a, b = feeds.closes(g, 45), feeds.closes(s, 45)
    days = shared_days(a, b)
    if len(days) <= sessions:
        raise ValueError(f"{g} 和 {s} 的共同交易日不足 {sessions + 1} 天")
    last, base = days[-1], days[-1 - sessions]
    rise_gold, rise_silver = ((p[last] / p[base] - 1) * 100 for p in (a, b))
    return reading(rise_silver - rise_gold, last,
                   f"Yahoo 收盘：{sessions} 个交易日白银 {rise_silver:+.1f}%（{s}），黄金 {rise_gold:+.1f}%（{g}）", yahoo_page(s),
                   黄金合约=yahoo_page(g))


def read_futures_excess(feeds: Feeds, gold_contracts: list[str], column: str) -> Row:
    (near, start), (far, end) = contracts(*gold_contracts, feeds.today, 2)
    a, b = feeds.closes(near, 45), feeds.closes(far, 45)
    last = shared_days(a, b)[-1]
    rates = feeds.treasury("daily_treasury_yield_curve", column)
    rate_day = at_or_before(rates, last, 7)
    rate = rates[rate_day]
    premium = (b[last] / a[last] - 1) * 365 / (end - start).days * 100
    return reading(premium - rate, last,
                   f"Yahoo 收盘：{near} {a[last]:,.1f}，{far} {b[last]:,.1f}，年化溢价 {premium:.2f}%；财政部 2 个月期利率 {rate:.2f}%",
                   yahoo_page(far), 近月合约=yahoo_page(near), 国债利率=treasury_page("daily_treasury_yield_curve", rate_day))


def read_gold_spx(feeds: Feeds, gold: str, index: str, years: int) -> Row:
    a, b = feeds.closes(gold, 366 * years + 60), feeds.index_closes(index)
    ratio = {d: a[d] / b[d] for d in shared_days(a, b)}
    last, rank = percentile(ratio, years)
    return reading(rank, last, f"黄金 {a[last]:,.1f} 美元 ÷ 标普 500 {b[last]:,.1f} 点 = {ratio[last]:.2f}", yahoo_page(gold),
                   标普500=yahoo_page("^GSPC"))


def read_gold_close(feeds: Feeds, gold: str = "GC=F") -> Row:
    points = feeds.closes(gold, 30)
    last = max(points)
    return reading(points[last], last, "Yahoo 收盘：COMEX 黄金近月合约", yahoo_page(gold))


READERS: dict[str, Callable[..., Row]] = {
    "real_yield": read_real_yield, "real_yield_30d": read_real_yield_30d, "mm_net_pct": read_mm_net_pct,
    "gold_silver": read_gold_silver, "silver_lead": read_silver_lead, "futures_excess": read_futures_excess,
    "gold_spx": read_gold_spx,
}
PRICE_SPEC = {"id": PRICE, "name": "金价", "valid": [100, 50000], "params": {}}


def collect(feeds: Feeds, indicators: list[Row], last: dict[str, Row]) -> tuple[list[Row], list[str]]:
    """One row per indicator plus the gold price. A failure repeats ``last`` and carries its reason."""
    rows, failures = [], []
    for spec in (*indicators, PRICE_SPEC):
        name = spec["id"]
        before = last.get(name)
        try:
            row = (read_gold_close if name == PRICE else READERS[name])(feeds, **spec["params"])
            low, high = spec["valid"]
            if not low <= row["value"] <= high:
                raise ValueError(f"读数 {row['value']:g} 超出合理范围 {low}–{high}")
            if before and row["asof"] < before["asof"]:
                raise ValueError(f"来源只到 {row['asof']}，比上次的 {before['asof']} 还旧")
        except Exception as exc:  # one broken source must not stop the others
            failures.append(f"{spec['name']}：{exc}")
            if before is None:
                continue
            row = {**{k: before[k] for k in ("value", "asof", "source", "url", "also") if k in before}, "failed": str(exc)}
        rows.append({"id": name, **row})
    return rows, failures


# ------------------------------------------------------------------- history

def load_indicators(path: Path = INDICATORS) -> list[Row]:
    rows = ac.load_indicators(path)
    if {r["id"] for r in rows} != READERS.keys():
        raise ValueError(f"{path}：指标 id 必须正好是 {'、'.join(READERS)}")
    return rows


def rows_of(readings: list[Row], run_date: str) -> dict[str, Row]:
    return {r["id"]: r for r in readings if r["run_date"] == run_date}


def days_since_regular(readings: list[Row], today: date) -> int | None:
    """An event run must not push the weekly schedule back, so only regular runs count."""
    return ac.days_since_last([r for r in readings if not r.get("trigger")], today)


def summarize(readings: list[Row], indicators: list[Row], run_date: str) -> dict[str, Any] | None:
    """The shared summary plus what is specific to gold: price, event trigger, failed sources."""
    summary = ac.summarize(readings, indicators, run_date, ZONES)
    if summary is None:
        return None
    now = rows_of(readings, run_date)
    for row in summary["indicators"]:
        row["failed"] = now[row["id"]].get("failed")
        row["also"] = now[row["id"]].get("also", [])
    price = now[PRICE]
    before = rows_of(readings, summary["previous_run"]).get(PRICE) if summary["previous_run"] else None
    summary["trigger"] = price.get("trigger")
    summary["price"] = {
        **{k: price[k] for k in ("value", "asof", "source", "url")}, "failed": price.get("failed"),
        "value_text": f"${price['value']:,.0f}",
        "change_pct": round((price["value"] / before["value"] - 1) * 100, 1) if before else None}
    return summary


# ----------------------------------------------------------------------- CLI

def fail(message: str, code: int = 1) -> int:
    print(message, file=sys.stderr)
    return code


def record(args: argparse.Namespace, indicators: list[Row], readings: list[Row]) -> int:
    run_date = args.date.isoformat()
    newest = max((r["run_date"] for r in readings), default="")
    trigger = (args.trigger or "").strip() or None
    if trigger and (word := advice_in(trigger)):
        return fail(f"--trigger 会显示在网页上，不能写「{word}」；只写发生了什么事")
    kept = readings
    if args.replace:
        if newest != run_date:
            return fail(f"--replace 只能更正最新一次（{newest or '无'}），旧行不改")
        kept = [r for r in readings if r["run_date"] != run_date]
        trigger = trigger or rows_of(readings, run_date)[PRICE].get("trigger")
    elif newest >= run_date:
        return fail(f"历史里已有 {newest} 的读数，不能再追加 {run_date}；更正当天的错误用 --replace")
    gap = days_since_regular(kept, args.date)
    if gap is not None and gap < INTERVAL_DAYS and not trigger:
        return fail(f"距上次例行更新不足 {INTERVAL_DAYS} 天，跳过；有重大事件时用 --trigger 写明原因", NOT_DUE)

    # Never carry from the run being replaced: its value may be the very error to correct.
    previous = max((r["run_date"] for r in kept), default="")
    rows, failures = collect(Feeds(args.date), indicators, rows_of(kept, previous))
    for failure in failures:
        print(f"取数失败 {failure}", file=sys.stderr)
    if len(rows) <= len(indicators):
        return fail("缺少读数，也没有上次可以沿用，未记录；请修好上面的来源再运行")
    if len(failures) == len(rows):
        return fail("所有来源都失败，未记录")
    before = ac.runs(kept, indicators, run_date)
    errors = ac.validate_rows([r for r in rows if r["id"] != PRICE], args.date, indicators,
                              before[max(before)] if before else {})
    if errors:
        return fail("读数没有通过检查，未记录：\n" + "\n".join(f"- {e}" for e in errors))
    stamp = {"run_date": run_date, **({"trigger": trigger} if trigger else {})}
    kept = kept + [{**stamp, **row} for row in rows]
    summary = summarize(kept, indicators, run_date)  # before saving, so a failure leaves the history intact
    ac.save_json(args.cache, kept)
    carried = f"，{len(failures)} 项取数失败沿用上次" if failures else ""
    print(f"已写入 {args.cache}：{run_date} 风险分 {summary['composite']:g}{carried}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--indicators", type=Path, default=INDICATORS)
    sub = parser.add_subparsers(dest="command", required=True)
    commands = {
        "due": f"exit 0 when {INTERVAL_DAYS} days have passed since the last regular run, else {NOT_DUE}",
        "record": "fetch all readings, check them and append them to the history",
        "show": "print the computed summary as JSON",
    }
    for name, text in commands.items():
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--date", type=date.fromisoformat, default=datetime.now(ac.TZ).date(),
                         help="run date, default today in Singapore")
        if name == "record":
            cmd.add_argument("--trigger", help="event that justifies an early run, e.g. 'FOMC 意外加息'")
            cmd.add_argument("--replace", action="store_true", help="fetch the newest run again, same date only")
    args = parser.parse_args(argv)

    try:
        indicators, readings = load_indicators(args.indicators), ac.load_readings(args.cache)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return fail(f"无法读取指标或历史读数：{exc}")
    if args.command == "record":
        return record(args, indicators, readings)
    if args.command == "show":
        summary = summarize(readings, indicators, args.date.isoformat())
        if summary is None:
            return fail(f"{args.cache} 里没有 {args.date} 的完整读数")
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0
    gap = days_since_regular(readings, args.date)
    if gap is not None and gap < INTERVAL_DAYS:
        print(f"距上次例行更新不足 {INTERVAL_DAYS} 天，跳过；有重大事件时用 record --trigger 写明原因")
        return NOT_DUE
    print("还没有例行更新，可以更新" if gap is None else f"距上次例行更新 {gap} 天，可以更新")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Readings, scoring and history for the AI capex risk monitor.

Eight indicators in three pillars are scored 0-100 with a linear ruler per indicator
(assets/indicators.json) and averaged by weight. Past readings are never rewritten;
history is always re-scored with the current rulers so runs stay comparable.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

SKILL_DIR = Path(__file__).resolve().parents[1]
GPU_SCRIPTS = SKILL_DIR.parent / "monitor-gpu-rental" / "scripts"
if str(GPU_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(GPU_SCRIPTS))
import gpu_rental as gr  # noqa: E402

INDICATORS = SKILL_DIR / "assets" / "indicators.json"
CACHE_DIR = Path("output/cache/market-data/ai-capex")
DEFAULT_CACHE = CACHE_DIR / "readings.json"
TZ = ZoneInfo("Asia/Singapore")
INTERVAL_DAYS = 3
DEFAULT_MAX_AGE = 120
FIELDS = ("run_date", "id", "value", "asof", "source", "url")
ZONES = ((70, "danger"), (50, "alert"), (30, "watch"), (0, "calm"))
MIN_GPU_TRENDS = 3
GPU_URLS = {"silicondata": gr.SD_BASE, "ornn": "https://data.ornn.com/preview"}
IPO_TICKER, IPO_PRICE = "ANT", 83.0
NOT_DUE = 3  # exit code of `due` when the last run is too recent

Row = dict[str, Any]
Zones = tuple[tuple[int, str], ...]  # (floor, code), highest first; other monitors pass their own


# --------------------------------------------------------------- definitions

def load_indicators(path: Path = INDICATORS) -> list[Row]:
    rows = json.loads(path.read_text(encoding="utf-8"))
    ids = [r["id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError(f"{path}：指标 id 重复")
    for r in rows:
        if r["risk_low"] == r["risk_high"] or r["weight"] <= 0:
            raise ValueError(f"{path}：{r['id']} 的风险区间或权重无效")
        r.setdefault("unit", "")
        r.setdefault("digits", 1)
        r.setdefault("signed", False)
        r.setdefault("max_age_days", DEFAULT_MAX_AGE)
    return rows


def pillars_of(indicators: list[Row]) -> list[str]:
    return list(dict.fromkeys(r["pillar"] for r in indicators))


# ------------------------------------------------------------------- scoring

def risk_score(value: float, low: float, high: float) -> int:
    """0 at risk_low, 100 at risk_high; low may exceed high when a smaller value is riskier."""
    raw = (value - low) / (high - low) * 100
    return math.floor(min(100.0, max(0.0, raw)) + 0.5)


def weighted(rows: list[Row]) -> float:
    total = sum(r["weight"] for r in rows)
    return round(sum(r["score"] * r["weight"] for r in rows) / total, 1)


def zone(score: float, zones: Zones = ZONES) -> str:
    return next(code for floor, code in zones if score >= floor)


def value_text(value: float, indicator: Row) -> str:
    rounded = round(value, indicator["digits"]) + 0.0  # + 0.0 turns -0.0 into 0.0
    sign = "+" if indicator["signed"] and rounded > 0 else ""
    return f"{sign}{rounded:.{indicator['digits']}f}{indicator['unit']}".replace("-", "−")


# --------------------------------------------------------------------- cache

def load_readings(path: Path) -> list[Row]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=path.parent, suffix=".tmp") as handle:
        handle.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    os.replace(handle.name, path)


def runs(readings: list[Row], indicators: list[Row], as_of: str | None = None) -> dict[str, dict[str, Row]]:
    """run_date -> id -> row, oldest first, only runs that cover every current indicator."""
    grouped: dict[str, dict[str, Row]] = {}
    for row in readings:
        if as_of is None or row["run_date"] <= as_of:
            grouped.setdefault(row["run_date"], {})[row["id"]] = row
    ids = {r["id"] for r in indicators}
    return {day: grouped[day] for day in sorted(grouped) if ids <= grouped[day].keys()}


def days_since_last(readings: list[Row], today: date) -> int | None:
    last = max((r["run_date"] for r in readings), default=None)
    return None if last is None else (today - date.fromisoformat(last)).days


def validate_rows(rows: Any, run_date: date, indicators: list[Row], previous: dict[str, Row]) -> list[str]:
    """Every problem in one pass; ``previous`` is the last run before this one."""
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return ["文件必须是对象列表"]
    errors = []
    ids = [r.get("id") for r in rows]
    for ind in indicators:
        if ids.count(ind["id"]) != 1:
            errors.append(f"{ind['id']}：需要正好 1 行，现在有 {ids.count(ind['id'])} 行")
    known = {r["id"] for r in indicators}
    for row in rows:
        name = row.get("id")
        if name not in known:
            errors.append(f"{name}：不在 indicators.json 里")
            continue
        value = row.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            errors.append(f"{name} value：必须是数字；没有新数据就沿用上次的 value 和 asof")
        if not re.search(r"[\u4e00-\u9fff]", row.get("source") if isinstance(row.get("source"), str) else ""):
            errors.append(f"{name} source：需要一句中文出处")
        if not re.match(r"https://\S+$", row.get("url") if isinstance(row.get("url"), str) else ""):
            errors.append(f"{name} url：需要 https 链接")
        try:
            asof = gr.parse_day(row.get("asof"))
        except ValueError:
            errors.append(f"{name} asof：日期要写成 YYYY-MM-DD")
            continue
        if asof > run_date:
            errors.append(f"{name} asof：{asof} 晚于更新日期 {run_date}")
        if name in previous and asof.isoformat() < previous[name]["asof"]:
            errors.append(f"{name} asof：{asof} 比上次的 {previous[name]['asof']} 还旧")
    return errors


# ------------------------------------------------------------------ analysis

def summarize(readings: list[Row], indicators: list[Row], run_date: str,
              zones: Zones = ZONES) -> dict[str, Any] | None:
    """Every number the report shows, for one run and the run before it."""
    history = runs(readings, indicators, run_date)
    if run_date not in history:
        return None

    def scored(day: str) -> list[Row]:
        out = []
        for ind in indicators:
            row = history[day][ind["id"]]
            out.append({
                **{k: ind[k] for k in ("id", "name", "pillar", "weight", "unit", "risk_low", "risk_high", "desc")},
                **{k: row[k] for k in ("value", "asof", "source", "url")},
                "value_text": value_text(row["value"], ind),
                "score": risk_score(row["value"], ind["risk_low"], ind["risk_high"]),
                "stale": (date.fromisoformat(day) - date.fromisoformat(row["asof"])).days > ind["max_age_days"],
            })
        return out

    days = list(history)
    before = days[-2] if len(days) > 1 else None
    now = scored(run_date)
    old = {r["id"]: r for r in scored(before)} if before else {}
    total = sum(r["weight"] for r in now)
    for r in now:
        prev = old.get(r["id"])
        r["carried"] = bool(prev) and (r["value"], r["asof"]) == (prev["value"], prev["asof"])
        r["previous_text"] = prev["value_text"] if prev else None
        r["score_change"] = r["score"] - prev["score"] if prev else None
        r["share"] = round(r["weight"] / total * 100, 1)
        r["impact"] = round(r["score_change"] * r["weight"] / total, 1) if prev else None
    composite = weighted(now)
    previous = weighted(list(old.values())) if old else None
    pillars = []
    for name in pillars_of(indicators):
        score = weighted([r for r in now if r["pillar"] == name])
        was = weighted([r for r in old.values() if r["pillar"] == name]) if old else None
        pillars.append({"name": name, "score": score,
                        "share": round(sum(r["weight"] for r in now if r["pillar"] == name) / total * 100, 1),
                        "change": None if was is None else round(score - was, 1)})
    movers = sorted((r for r in now if r["score_change"]), key=lambda r: -abs(r["score_change"] * r["weight"]))
    return {
        "run_date": run_date, "previous_run": before,
        "as_of": max(r["asof"] for r in now), "oldest": min(r["asof"] for r in now),
        "composite": composite, "previous": previous,
        "change": None if previous is None else round(composite - previous, 1),
        "zone": zone(composite, zones), "previous_zone": None if previous is None else zone(previous, zones),
        "stale_weight": round(sum(r["weight"] for r in now if r["stale"]) / total * 100),
        "pillars": pillars, "indicators": now, "movers": [r["id"] for r in movers[:2]],
        "history": [[day, weighted(scored(day))] for day in days],
    }


# ------------------------------------------------------- automatic readings

def gpu_rows(cache: Path, today: date) -> list[Row]:
    """Average four-week change and share of rising readings, from the GPU rental cache."""
    data = gr.summarize(gr.load_cache(cache), today)
    main, check = gr.SOURCES[data["primary"]], gr.SOURCES[data["check"]]
    # An outdated card has no trend, so neither its change nor its date may count.
    main_rows = [(g["month"], g["date"]) for g in data["gpus"] if g["month"] is not None]
    check_rows = [(g["check_month"], g["check_date"]) for g in data["gpus"] if g["check_month"] is not None]
    months, checks = [v for v, _ in main_rows], [v for v, _ in check_rows]
    if len(months) < MIN_GPU_TRENDS:
        raise ValueError(f"{cache} 里能算四周涨跌的显卡不足 {MIN_GPU_TRENDS} 张，请先运行 gpu_rental.py fetch")
    average = sum(months) / len(months)
    both = months + checks
    rising = sum(v >= gr.TREND_FLAT for v in both)
    other = f"；{check} 平均 {sum(checks) / len(checks):+.1f}%" if checks else ""
    return [
        {"id": "gpu_rent_1m", "value": round(average, 1), "asof": min(day for _, day in main_rows),
         "url": GPU_URLS[data["primary"]],
         "source": f"{main} {len(months)} 张卡四周平均{other}".replace("-", "−")},
        {"id": "gpu_breadth", "value": round(rising / len(both) * 100, 1),
         "asof": min(day for _, day in main_rows + check_rows),
         "url": GPU_URLS[data["check"] if checks else data["primary"]],
         "source": f"{main}{f' 与 {check}' if checks else ''} 共 {len(both)} 个读数，{rising} 个四周涨 {gr.TREND_FLAT:g}% 以上"},
    ]


def ipo_row(today: date) -> Row:
    import yfinance as yf

    closes = yf.Ticker(IPO_TICKER).history(
        start=(today - timedelta(days=14)).isoformat(), end=(today + timedelta(days=1)).isoformat(),
        auto_adjust=False)["Close"].dropna()
    # A bar stamped today may still be trading, so only finished sessions count.
    new_york = datetime.now(ZoneInfo("America/New_York"))
    closes = closes[[d.date() < new_york.date() or new_york.hour >= 17 for d in closes.index]]
    if closes.empty:
        raise ValueError(f"Yahoo Finance 没有返回 {IPO_TICKER} 的收盘价")
    price = float(closes.iloc[-1])
    return {"id": "anth_ipo_disc", "value": round((IPO_PRICE - price) / IPO_PRICE * 100, 1),
            "asof": closes.index[-1].date().isoformat(), "url": f"https://finance.yahoo.com/quote/{IPO_TICKER}/history/",
            "source": f"{IPO_TICKER} 收盘 ${price:.2f}，发行价 ${IPO_PRICE:.0f}（Yahoo Finance）"}


def draft(readings: list[Row], indicators: list[Row], today: date, gpu_cache: Path) -> tuple[list[Row], list[str]]:
    """One row per indicator: computed where possible, otherwise the last reading to verify or replace."""
    before = runs(readings, indicators, (today - timedelta(days=1)).isoformat())
    last = before[max(before)] if before else {}
    fresh: dict[str, Row] = {}
    failures = []
    for label, job in (("GPU 租金", lambda: gpu_rows(gpu_cache, today)), (IPO_TICKER, lambda: [ipo_row(today)])):
        try:
            fresh.update({r["id"]: r for r in job()})
        except Exception as exc:  # a missing source must not block the manual readings
            failures.append(f"{label}：{exc}")
    empty = {"value": None, "asof": None, "source": "", "url": ""}
    rows = []
    for ind in indicators:
        source = fresh.get(ind["id"]) or last.get(ind["id"]) or empty
        rows.append({"id": ind["id"], **{k: source[k] for k in FIELDS[2:]},
                     "status": "自动" if ind["id"] in fresh else "待查：沿用上次" if ind["id"] in last else "待查",
                     "how": ind["how"]})
    return rows, failures


# ----------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    parser.add_argument("--indicators", type=Path, default=INDICATORS)
    sub = parser.add_subparsers(dest="command", required=True)
    today = datetime.now(TZ).date()
    commands = {
        "due": f"exit 0 when {INTERVAL_DAYS} days have passed since the last run, else {NOT_DUE}",
        "draft": "write a readings draft: automatic values filled in, the rest to verify",
        "record": "check a finished draft and append it to the history",
        "show": "print the computed summary as JSON",
    }
    for name, text in commands.items():
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--date", type=date.fromisoformat, default=today, help="run date, default today in Singapore")
        if name == "draft":
            cmd.add_argument("--gpu-cache", type=Path, default=gr.DEFAULT_CACHE)
        if name in ("draft", "record"):
            cmd.add_argument("--file", type=Path, help="default: draft-{date}.json next to the cache")
        if name == "record":
            cmd.add_argument("--force", action="store_true", help="record although the last run is recent")
            cmd.add_argument("--replace", action="store_true", help="correct the newest run, same date only")
    args = parser.parse_args(argv)
    run_date = args.date.isoformat()

    try:
        indicators, readings = load_indicators(args.indicators), load_readings(args.cache)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"无法读取指标或历史读数：{exc}", file=sys.stderr)
        return 1
    gap = days_since_last(readings, args.date)

    if args.command == "due":
        if gap is not None and gap < INTERVAL_DAYS:
            print(f"距上次更新不足 {INTERVAL_DAYS} 天，跳过")
            return NOT_DUE
        print("还没有历史读数，可以更新" if gap is None else f"距上次更新 {gap} 天，可以更新")
        return 0

    if args.command == "show":
        summary = summarize(readings, indicators, run_date)
        if summary is None:
            print(f"{args.cache} 里没有 {run_date} 的完整读数", file=sys.stderr)
            return 1
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    path = args.file or args.cache.parent / f"draft-{run_date}.json"
    if args.command == "draft":
        if path.exists():
            print(f"{path} 已存在，不覆盖；要重来请先删掉它", file=sys.stderr)
            return 1
        rows, failures = draft(readings, indicators, args.date, args.gpu_cache)
        save_json(path, rows)
        for failure in failures:
            print(f"未自动取得 {failure}", file=sys.stderr)
        print(f"已写入 {path}：自动 {sum(r['status'] == '自动' for r in rows)} 项，"
              f"待查 {sum(r['status'] != '自动' for r in rows)} 项")
        return 0

    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"无法读取 {path}：{exc}", file=sys.stderr)
        return 1
    newest = max((r["run_date"] for r in readings), default="")
    kept = readings
    if args.replace:
        if newest != run_date:
            print(f"--replace 只能改最新一次（{newest or '无'}），旧行不改", file=sys.stderr)
            return 1
        kept = [r for r in readings if r["run_date"] != run_date]
    elif newest >= run_date:
        print(f"历史里已有 {newest} 的读数，不能再追加 {run_date}；改正当天的错误用 --replace", file=sys.stderr)
        return 1
    elif gap is not None and gap < INTERVAL_DAYS and not args.force:
        print(f"距上次更新不足 {INTERVAL_DAYS} 天，跳过；确实要记用 --force", file=sys.stderr)
        return NOT_DUE
    before = runs(kept, indicators, run_date)
    errors = validate_rows(rows, args.date, indicators, before[max(before)] if before else {})
    if errors:
        print("读数需要修改：\n" + "\n".join(f"- {e}" for e in errors), file=sys.stderr)
        return 1
    kept = kept + [{"run_date": run_date, **{k: row[k] for k in FIELDS[1:]}} for row in rows]
    summary = summarize(kept, indicators, run_date)  # before saving, so a failure leaves the history intact
    save_json(args.cache, kept)
    print(f"已写入 {args.cache}：{run_date} 共 {len(rows)} 行，综合系数 {summary['composite']:g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Daily closes of the registered indices, shared by the index monitors.

One CSV per index at ``{cache root}/index-cycle/{CODE}-close.csv`` with
``date,close``, plus ``_status.json`` recording source, coverage and the outcome
of the last fetch. Each index has one source, ``close_source`` in the registry.

Every fetch covers the full history and replaces the whole file, so a file never
mixes sources. The new series is first compared with the existing file: when it
is empty, older, or differs in past sessions or closes, the old file stays and the
index is marked stale.

Subcommands:
    fetch   refresh the closes of registered indices
    show    coverage, source and staleness per index, without network access
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

import pandas as pd

import cache_paths
import daily_bars
from cache_paths import RefreshLocked, refresh_lock, write_atomic
from daily_bars import IndexReport

EARLIEST = "1900-01-01"
FAR_FUTURE = "2050-12-31"
CSINDEX_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
CNINDEX_URL = "https://hq.cnindex.com.cn/market/market/getIndexDailyDataWithDataFormat"
EASTMONEY_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
# Eastmoney refuses every connection for spells of 10-20 seconds; outlast them.
RETRY_PAUSES = (5, 10, 20)

# Vendors differ by rounding (<0.01% seen); anything larger is another series.
MAX_DRIFT = 0.0002
# Yahoo serves float32: without rounding, 10.2 arrives as 10.1999998 and misses a
# 20% reversal line that the published close touches.
DECIMALS = 4
REPLACE_HINT = "核对新数据无误后可用 --replace 覆盖"
# The longest holiday closures leave 11-12 days between two sessions.
MAX_SILENT_DAYS = 12


# --------------------------------------------------------------------------
# Sources
# --------------------------------------------------------------------------


def download_yahoo(symbol: str, start: str) -> pd.Series:
    import yfinance as yf  # network path only

    # An explicit start: period="max" only reaches back 99 years. Raw closes: indices
    # pay no dividends, yet Yahoo "adjusts" ^SOX before 2013 by about 0.05%.
    raw = yf.download(symbol, start=start, auto_adjust=False, progress=False)
    if raw is None or raw.empty:
        return pd.Series(dtype=float)
    close = raw["Close"]
    return close.iloc[:, 0] if isinstance(close, pd.DataFrame) else close


def _get_json(url: str, params: dict) -> dict:
    import requests  # network path only

    response = requests.get(url, params=params, timeout=20,
                            headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    return response.json()


def _series(rows: Iterable[tuple[str, object]], asked: str, returned: str) -> pd.Series:
    if returned != asked:
        raise ValueError(f"asked for {asked}, got {returned}")
    days, closes = zip(*rows)
    return pd.Series(closes, index=pd.to_datetime(list(days)), dtype=float).sort_index()


def download_csindex(symbol: str, start: str) -> pd.Series:
    """China Securities Index Co. Needs a real ``start``: for an earlier one the
    site invents a row on that day."""
    return parse_csindex(_get_json(CSINDEX_URL, {
        "indexCode": symbol, "startDate": start.replace("-", ""),
        "endDate": FAR_FUTURE.replace("-", "")}), symbol)


def parse_csindex(payload: dict, symbol: str) -> pd.Series:
    rows = payload.get("data")
    if not rows:
        return pd.Series(dtype=float)
    return _series(((row["tradeDate"], row["close"]) for row in rows),
                   symbol, rows[0]["indexCode"])


def download_cnindex(symbol: str, start: str) -> pd.Series:
    """Shenzhen Securities Information Co., publisher of the ChiNext index."""
    return parse_cnindex(_get_json(CNINDEX_URL, {
        "indexCode": symbol, "startDate": start, "endDate": FAR_FUTURE,
        "frequency": "day"}), symbol)


def parse_cnindex(payload: dict, symbol: str) -> pd.Series:
    data = payload.get("data") or {}
    if not data.get("data"):
        return pd.Series(dtype=float)
    day, close = data["item"].index("timestamp"), data["item"].index("close")
    return _series(((row[day], row[close]) for row in data["data"]), symbol, data["indexCode"])


def download_eastmoney(symbol: str, start: str) -> pd.Series:
    """``symbol`` is a secid such as ``124.HSTECH``."""
    return parse_eastmoney(_get_json(EASTMONEY_URL, {
        "secid": symbol, "klt": 101, "fqt": 0, "fields1": "f1,f2,f3", "fields2": "f51,f53",
        "beg": start.replace("-", ""), "end": FAR_FUTURE.replace("-", ""), "lmt": 100000}), symbol)


def parse_eastmoney(payload: dict, symbol: str) -> pd.Series:
    data = payload.get("data") or {}
    if not data.get("klines"):
        return pd.Series(dtype=float)
    return _series((line.split(",") for line in data["klines"]),
                   symbol, f"{data.get('market')}.{data.get('code')}")


# provider in the registry -> (label, download)
PROVIDERS: dict[str, tuple[str, Callable[[str, str], pd.Series]]] = {
    "yahoo": ("Yahoo Finance", download_yahoo),
    "csindex": ("中证指数官网", download_csindex),
    "cnindex": ("国证指数官网", download_cnindex),
    "eastmoney": ("东方财富", download_eastmoney),
}


def download(entry: dict) -> pd.Series:
    """Closes of one registry entry as the source returns them, running session included."""
    source = entry["close_source"]
    start = source.get("start", EARLIEST)
    closes = PROVIDERS[source["provider"]][1](source["symbol"], start)
    return closes.loc[start:] if len(closes) else closes


# --------------------------------------------------------------------------
# Cache files
# --------------------------------------------------------------------------


def status_path(root: Path | None = None) -> Path:
    return cache_paths.index_close_path("_", root).with_name(daily_bars.STATUS_NAME)


def load_status(root: Path | None = None) -> dict[str, dict]:
    path = status_path(root)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def read_closes(code: str, root: Path | None = None) -> pd.Series | None:
    path = cache_paths.index_close_path(code, root)
    if not path.exists():
        return None
    try:
        closes = pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0].astype(float)
        closes.index = pd.DatetimeIndex(closes.index)
    except (ValueError, TypeError, IndexError) as exc:
        raise ValueError(f"旧文件无法读取：{path}（{exc}）") from exc
    closes = closes.dropna().sort_index()
    return closes[~closes.index.duplicated(keep="last")]


def rejection(old: pd.Series | None, new: pd.Series) -> str | None:
    """Why ``new`` must not replace ``old`` (None = safe to replace)."""
    if new.empty:
        return "返回为空"
    if old is None or old.empty:
        return None
    if new.index[-1] < old.index[-1]:
        return f"最新日期倒退（{old.index[-1].date()} → {new.index[-1].date()}）"
    # Past sessions are settled. One more or one less can move a turning point, and
    # tolerating a few would let the gaps add up from one refresh to the next.
    lost = old.index.difference(new.index)
    extra = new.index[new.index < old.index[-1]].difference(old.index)
    changed = [f"{word} {len(days)} 个（{_date_list(days)}）"
               for word, days in (("少了", lost), ("多了", extra)) if len(days)]
    if changed:
        return f"历史交易日与旧文件不同：{'，'.join(changed)}；{REPLACE_HINT}"
    # The last old close may have been stored before the vendor settled it.
    shared = old.index[:-1].intersection(new.index)
    drift = (new[shared] / old[shared] - 1).abs()
    wrong = drift[drift > MAX_DRIFT]
    if len(wrong):
        return (f"与旧文件有 {len(wrong)} 个交易日的收盘不一致"
                f"（最大 {wrong.max():.2%}，{wrong.idxmax().date()}）；{REPLACE_HINT}")
    return None


def _date_list(days: pd.DatetimeIndex, limit: int = 5) -> str:
    shown = "、".join(str(day.date()) for day in days[:limit])
    return shown if len(days) <= limit else f"{shown} 等"


# --------------------------------------------------------------------------
# Refreshing
# --------------------------------------------------------------------------


@dataclass
class RefreshResult:
    updated: list[str] = field(default_factory=list)
    stale: dict[str, str] = field(default_factory=dict)  # code -> reason


def refresh(entries: Iterable[dict], root: Path | None = None, *,
            fetch: Callable[[dict], pd.Series] = download, replace: bool = False,
            now: datetime | None = None, locked: bool = False) -> RefreshResult:
    """Fetch each index and replace its file when the new history is sound.

    ``replace`` skips the comparison with the old file, for a deliberate change
    of source. An empty result never replaces anything. ``locked`` means the
    caller already holds the refresh lock of ``root``.
    """
    result = RefreshResult()
    with refresh_lock(root, held=locked):
        status = load_status(root)
        for entry in entries:
            code = entry["code"]
            raw, reason = download_with_retries(entry, fetch)
            stamp = now or datetime.now(timezone.utc)
            checked = stamp.isoformat(timespec="seconds")
            if reason is None:
                try:
                    new = clean_closes(raw, entry, stamp)
                    reason = rejection(None if replace else read_closes(code, root), new)
                except ValueError as exc:
                    reason = str(exc)
            if reason is None:
                write_atomic(cache_paths.index_close_path(code, root), new.to_csv(
                    header=["close"], index_label="date", date_format="%Y-%m-%d",
                    lineterminator="\n"))
                source = entry["close_source"]
                status[code] = {
                    "status": "ok", "source": PROVIDERS[source["provider"]][0],
                    "symbol": source["symbol"], "updated_at": checked,
                    "first": str(new.index[0].date()), "last": str(new.index[-1].date()),
                    "rows": len(new)}
                result.updated.append(code)
            else:
                status[code] = {**status.get(code, {}), "status": "stale",
                                "reason": reason, "failed_at": checked}
                result.stale[code] = reason
            write_atomic(status_path(root), json.dumps(
                status, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return result


def download_with_retries(entry: dict, fetch: Callable[[dict], pd.Series] = download,
                          ) -> tuple[pd.Series, str | None]:
    """The raw closes, or the reason there are none after every retry."""
    raw, reason = pd.Series(dtype=float), "返回为空"
    for pause in (0, *RETRY_PAUSES):
        time.sleep(pause)
        try:
            raw, reason = fetch(entry), "返回为空"
        except Exception as exc:  # vendor/network errors vary; old files must survive all
            reason = f"抓取出错：{type(exc).__name__}: {exc}"
        if len(raw):
            return raw, None
    return raw, reason


# Registry ``market`` field -> key in ``daily_bars.MARKETS``. Needed for non-US
# indices whose Yahoo symbol carries no suffix (such as ^HSI and ^N225).
MARKET_SUFFIX = {"US": "", "CN": "SS", "HK": "HK", "JP": "T"}


def market_key(entry: dict) -> str:
    """Market key in ``daily_bars.MARKETS`` for trading-hours cutoff."""
    market = str(entry.get("market") or "").strip().upper()
    if market:
        if market not in MARKET_SUFFIX:
            raise ValueError(f"{entry.get('code')}: 未知市场 {market!r}")
        return MARKET_SUFFIX[market]
    return entry["yahoo_symbol"].partition(".")[2]


def clean_closes(raw: pd.Series, entry: dict, now: datetime) -> pd.Series:
    """Keep finished weekday sessions with a usable close, in date order."""
    raw = raw[pd.DatetimeIndex(raw.index).dayofweek < 5]  # no source has real weekend closes
    return daily_bars.clean_sessions(raw.to_frame("close"), market_key(entry), now)["close"].round(DECIMALS)


def lag(entry: dict, last: pd.Timestamp, root: Path | None = None,
        now: datetime | None = None) -> str | None:
    """Why closes ending on ``last`` are behind the market (None = not known to be).

    A source can keep answering and still stop updating. The constituents in the
    shared pool show which sessions took place, without a holiday calendar.
    """
    try:
        members = daily_bars.constituents(entry)
    except (OSError, ValueError, KeyError):
        members = []
    bars = daily_bars.load_status(root)
    reached = sorted((bars.get(s, {}).get("last", "") for s in members), reverse=True)
    if reached:
        newest = reached[(len(members) + 1) // 2 - 1]  # at least half of all members got there
        if newest > str(last.date()):
            return f"成分股日线已到 {newest}"
    silent = ((now or datetime.now(timezone.utc)).date() - last.date()).days
    return f"已 {silent} 天没有新收盘" if silent > MAX_SILENT_DAYS else None


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def report_index(entry: dict, root: Path | None = None) -> IndexReport:
    """What the cache holds for one index, without network access."""
    code = entry["code"]
    status = load_status(root).get(code, {})
    failed = status.get("reason") if status.get("status") == "stale" else None
    try:
        closes = read_closes(code, root)
    except ValueError as exc:
        return IndexReport(f"{code}:", problems=[str(exc)])
    if closes is None or closes.empty:
        return IndexReport(f"{code}:", problems=["没有收盘数据" + (f"：{failed}" if failed else "")])
    last = closes.index[-1]
    source = f"{status['source']} {status['symbol']}" if "source" in status else "未记录"
    report = IndexReport(f"{code}: 截止日 {last.date()}，{closes.index[0].date()} 起 "
                         f"{len(closes)} 行，来源 {source}", str(last.date()))
    if failed:
        report.problems.append(f"过期：{failed}（保留旧文件）")
    behind = lag(entry, last, root)
    if behind:
        report.problems.append(f"落后：{behind}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("fetch", "refresh the closes"), ("show", "report coverage offline")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--code", action="append", help="registered index code, repeatable")
        cmd.add_argument("--all", action="store_true", help="every registered index")
        cmd.add_argument("--cache-root", type=Path,
                         help=f"default: ${cache_paths.CACHE_DIR_ENV} or "
                              f"{cache_paths.DEFAULT_CACHE_ROOT}")
        if name == "fetch":
            cmd.add_argument("--replace", action="store_true",
                             help="overwrite without comparing with the old file, after a "
                                  "checked change of source; needs --code")
    args = parser.parse_args(argv)
    if args.command == "fetch" and args.replace and args.all:
        parser.error("--replace needs explicit --code, not --all")
    entries = daily_bars.select_entries(args.code, args.all)

    if args.command == "fetch":
        try:
            result = refresh(entries, args.cache_root, replace=args.replace)
        except RefreshLocked as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"更新 {len(result.updated)} 个指数，失败 {len(result.stale)} 个")
    healthy = [report_index(entry, args.cache_root).print() for entry in entries]
    return 0 if all(healthy) else 1


if __name__ == "__main__":
    sys.exit(main())

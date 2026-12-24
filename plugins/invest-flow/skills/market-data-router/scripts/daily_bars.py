#!/usr/bin/env python3
"""Shared pool of adjusted daily bars for the constituents of registered indices.

One CSV per security under ``{cache root}/daily-bars/{SYMBOL}.csv`` with
``date,close,volume`` (``close`` is adjusted for splits and dividends), plus
``_status.json`` recording how the last fetch of each security ended.

Every fetch covers the full range and replaces the whole file. New bars are
never appended to old ones: adjusted history changes with each dividend or
split, so a spliced file would mix two adjustment bases. A fetch that comes
back empty, clearly shorter, or older keeps the existing file and marks the
security stale.

Subcommands:
    fetch   refresh the pool for registered indices, each security once
    show    coverage and stale securities per index, without network access
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

import pandas as pd

import cache_paths
from cache_paths import RefreshLocked, refresh_lock, write_atomic

SKILLS_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = SKILLS_ROOT / "monitor-market-regime" / "assets" / "index-registry.json"

DEFAULT_START = "2021-01-01"
CHUNK_SIZE = 100
STATUS_NAME = "_status.json"
COLUMNS = ["close", "volume"]

# A refreshed file may lose a few bars to vendor clean-ups, not whole months.
MIN_ROWS_KEPT = 0.95
MAX_START_SHIFT_DAYS = 30

# Breadth cutoff: the last session on which enough members have a close.
MIN_COVERAGE = 0.95
SUSPENDED_AFTER_SESSIONS = 5
MAX_SUSPENDED = 0.05  # more members than this stopping at once is a data problem
STRAY_COVERAGE = 0.50  # dates below this are vendor noise, not sessions

# Yahoo suffix -> (time zone, regular close). Bars of the running session are
# dropped until the close plus a margin for the closing auction and vendor lag.
MARKETS = {
    "": ("America/New_York", time(16, 0)),
    "SS": ("Asia/Shanghai", time(15, 0)),
    "SZ": ("Asia/Shanghai", time(15, 0)),
    "HK": ("Asia/Hong_Kong", time(16, 0)),
    "T": ("Asia/Tokyo", time(15, 30)),
}
CLOSE_MARGIN = timedelta(minutes=30)
SYMBOL_RE = re.compile(r"[A-Z0-9][A-Z0-9-]*(\.[A-Z]{1,3})?")

Downloader = Callable[[list[str], str], dict[str, pd.DataFrame]]


# --------------------------------------------------------------------------
# Registered indices and constituents
# --------------------------------------------------------------------------


def load_registry(path: Path = REGISTRY_PATH) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["indices"]


def load_ticker_list(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [ln.split("#")[0].strip() for ln in lines if ln.split("#")[0].strip()]


def constituents(entry: dict) -> list[str]:
    """Members of a registry entry; ``constituents_file`` is relative to skills/."""
    path = SKILLS_ROOT / entry["constituents_file"]
    members = load_ticker_list(path)
    if not members:
        raise ValueError(f"成分清单为空：{path}")
    return members


# --------------------------------------------------------------------------
# Pool files
# --------------------------------------------------------------------------


def market_of(symbol: str) -> str:
    if not SYMBOL_RE.fullmatch(symbol):
        raise ValueError(f"not a Yahoo symbol: {symbol!r}")
    suffix = symbol.partition(".")[2]
    if suffix not in MARKETS:
        raise ValueError(f"{symbol}: no trading hours known for suffix .{suffix}")
    return suffix


def bars_path(symbol: str, root: Path | None = None) -> Path:
    market_of(symbol)
    return cache_paths.daily_bars_dir(root) / f"{symbol}.csv"


def read_bars(symbol: str, root: Path | None = None) -> pd.DataFrame | None:
    path = bars_path(symbol, root)
    if not path.exists():
        return None
    bars = pd.read_csv(path, index_col="date", parse_dates=["date"])
    return bars[COLUMNS].astype(float)


def load_status(root: Path | None = None) -> dict[str, dict]:
    path = cache_paths.daily_bars_dir(root) / STATUS_NAME
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------


def download_yahoo(symbols: list[str], start: str) -> dict[str, pd.DataFrame]:
    """Adjusted daily bars per symbol; symbols without data are left out."""
    import yfinance as yf  # network path only

    raw = yf.download(symbols, start=start, auto_adjust=True, progress=False,
                      group_by="ticker")
    out = {}
    for symbol in symbols:
        if raw is None or symbol not in raw.columns.get_level_values(0):
            continue
        frame = raw[symbol][["Close", "Volume"]].set_axis(COLUMNS, axis=1)
        if frame["close"].notna().any():
            out[symbol] = frame
    return out


def clean_sessions(frame: pd.DataFrame, market: str, now: datetime) -> pd.DataFrame:
    """Keep finished sessions of ``market`` with a usable close, in date order."""
    zone, close_at = MARKETS[market]
    local = now.astimezone(ZoneInfo(zone))
    finished = datetime.combine(local.date(), close_at, local.tzinfo) + CLOSE_MARGIN
    today = pd.Timestamp(local.date())
    index = pd.DatetimeIndex(frame.index).tz_localize(None).normalize()
    frame = frame.set_axis(index, axis=0).sort_index()
    frame = frame[~frame.index.duplicated(keep="last")]
    done = frame.index <= today if local >= finished else frame.index < today
    return frame[done & (frame["close"] > 0)]


def clean_bars(bars: pd.DataFrame, symbol: str, now: datetime) -> pd.DataFrame:
    return clean_sessions(bars, market_of(symbol), now)


def rejection(old: pd.DataFrame | None, new: pd.DataFrame) -> str | None:
    """Why ``new`` must not replace ``old`` (None = safe to replace)."""
    if new.empty:
        return "返回为空"
    if old is None or old.empty:
        return None
    if new.index[-1] < old.index[-1]:
        return f"最新日期倒退（{old.index[-1].date()} → {new.index[-1].date()}）"
    shift = (new.index[0] - old.index[0]).days
    if shift > MAX_START_SHIFT_DAYS or len(new) < len(old) * MIN_ROWS_KEPT:
        return f"历史变短（{len(old)} → {len(new)} 行，起始 {new.index[0].date()}）"
    return None


@dataclass
class RefreshResult:
    updated: list[str] = field(default_factory=list)
    stale: dict[str, str] = field(default_factory=dict)  # symbol -> reason
    latest: dict[str, str] = field(default_factory=dict)  # symbol -> last bar on disk


def refresh(symbols: Iterable[str], root: Path | None = None, *,
            start: str = DEFAULT_START, download: Downloader = download_yahoo,
            now: datetime | None = None, locked: bool = False) -> RefreshResult:
    """Fetch each distinct symbol and replace its file when the data is sound.

    Symbols missing from a batch are retried once. Batches never mix markets.
    ``locked`` means the caller already holds the refresh lock of ``root``.
    """
    by_market: dict[str, list[str]] = {}
    for symbol in dict.fromkeys(symbols):
        by_market.setdefault(market_of(symbol), []).append(symbol)

    result = RefreshResult()
    with refresh_lock(root, held=locked):
        status = load_status(root)
        status_path = cache_paths.daily_bars_dir(root) / STATUS_NAME
        for members in by_market.values():
            for at in range(0, len(members), CHUNK_SIZE):
                chunk = members[at:at + CHUNK_SIZE]
                fetched, error = _download(download, chunk, start)
                missing = [s for s in chunk if s not in fetched]
                if missing:
                    retried, error = _download(download, missing, start)
                    fetched.update(retried)
                stamp = now or datetime.now(timezone.utc)
                for symbol in chunk:
                    _store(symbol, fetched.get(symbol), error, stamp, root, status, result)
                write_atomic(status_path, json.dumps(
                    status, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    return result


def _download(download: Downloader, symbols: list[str],
              start: str) -> tuple[dict[str, pd.DataFrame], str | None]:
    try:
        return dict(download(symbols, start)), None
    except Exception as exc:  # vendor/network errors vary; old files must survive all
        return {}, f"抓取出错：{type(exc).__name__}: {exc}"


def _store(symbol: str, raw: pd.DataFrame | None, error: str | None, stamp: datetime,
           root: Path | None, status: dict[str, dict], result: RefreshResult) -> None:
    old = read_bars(symbol, root)
    new = clean_bars(raw, symbol, stamp) if raw is not None else pd.DataFrame(columns=COLUMNS)
    reason = rejection(old, new)
    if raw is None and error:
        reason = error
    checked = stamp.isoformat(timespec="seconds")
    if reason is None:
        write_atomic(bars_path(symbol, root), new.to_csv(
            index_label="date", date_format="%Y-%m-%d", lineterminator="\n"))
        status[symbol] = {"status": "ok", "source": "Yahoo Finance", "updated_at": checked,
                          "last": str(new.index[-1].date()), "rows": len(new)}
        result.updated.append(symbol)
        result.latest[symbol] = status[symbol]["last"]
        return
    kept = status.get(symbol, {})
    status[symbol] = {**kept, "status": "stale", "reason": reason, "failed_at": checked}
    result.stale[symbol] = reason
    if old is not None and not old.empty:
        result.latest[symbol] = str(old.index[-1].date())


# --------------------------------------------------------------------------
# Reading one index out of the pool
# --------------------------------------------------------------------------


@dataclass
class PoolCloses:
    closes: pd.DataFrame  # date x member; members without a file are all-NaN
    missing: list[str]
    stale: dict[str, str]
    first: dict[str, pd.Timestamp]  # symbol -> first bar on file, before any slicing
    frozen: dict[str, str] = field(default_factory=dict)  # symbol -> last traded day


def frozen_since(bars: pd.DataFrame) -> str | None:
    """Last traded day when the file ends in a run of untraded, unchanged bars.

    Yahoo fills suspensions, and symbols it stopped updating, with the last
    close at zero volume. The bars are kept (a gap would make the member
    ineligible for the whole lookback), but readers need to know. Zero volume
    alone is not enough: Yahoo also lacks volume on some real sessions.
    """
    traded = (bars["volume"] > 0) | (bars["close"] != bars["close"].shift())
    if not len(traded) or traded.iloc[-SUSPENDED_AFTER_SESSIONS - 1:].any():
        return None
    return str(traded[traded].index[-1].date())


def load_closes(symbols: list[str], root: Path | None = None, start: str | None = None,
                end: str | None = None) -> PoolCloses:
    """Wide close table for one index, on that index's own trading days."""
    if len({MARKETS[market_of(s)][0] for s in symbols}) > 1:
        raise ValueError("one table cannot mix markets with different trading days")
    status = load_status(root)
    columns, missing, first, frozen = {}, [], {}, {}
    for symbol in symbols:
        bars = read_bars(symbol, root)
        if bars is None or bars.empty:
            missing.append(symbol)
        else:
            columns[symbol] = bars["close"]
            first[symbol] = bars.index[0]
            since = frozen_since(bars.loc[:end])
            if since:
                frozen[symbol] = since
    closes = pd.DataFrame(columns).sort_index().reindex(columns=symbols)
    stale = {s: status[s].get("reason", "") for s in symbols
             if status.get(s, {}).get("status") == "stale" and s not in missing}
    return PoolCloses(closes.loc[start:end], missing, stale, first, frozen)


def listed_table(pool: PoolCloses) -> pd.DataFrame:
    """Which members were listed on each date, going by their first bar on file."""
    dates = pool.closes.index
    return pd.DataFrame({s: dates >= pool.first[s] if s in pool.first else False
                         for s in pool.closes.columns}, index=dates, dtype=bool)


def coverage(pool: PoolCloses) -> pd.Series:
    """Share of the members expected to have a close on each date that have one.

    Members not listed yet are not expected to have one. Neither are members
    whose fetch succeeded but whose bars stopped more than
    SUSPENDED_AFTER_SESSIONS sessions earlier: they are suspended. When more
    than MAX_SUSPENDED of the listed members stopped, the vendor is late and
    they all count as missing. Members with a failed fetch or no file always do.
    """
    has_close = pool.closes.notna()
    listed = listed_table(pool)
    recent = has_close.rolling(SUSPENDED_AFTER_SESSIONS + 1, min_periods=1).max().astype(bool)
    suspended = listed & ~recent
    suspended[[s for s in suspended.columns if s in pool.stale]] = False
    plausible = suspended.sum(axis=1) <= MAX_SUSPENDED * listed.sum(axis=1)
    excused = suspended.sum(axis=1).where(plausible, 0)
    expected = listed.sum(axis=1) + len(pool.missing) - excused
    return has_close.sum(axis=1) / expected.clip(lower=1)


def coverage_cutoff(pool: PoolCloses, min_coverage: float = MIN_COVERAGE) -> pd.Timestamp | None:
    """Last session on which at least ``min_coverage`` of expected members have a close."""
    share = coverage(pool)
    covered = share.index[share >= min_coverage]
    return covered[-1] if len(covered) else None


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def select_entries(codes: list[str] | None, everything: bool) -> list[dict]:
    registry = {entry["code"]: entry for entry in load_registry()}
    if everything:
        return list(registry.values())
    unknown = [c for c in codes or [] if c.upper() not in registry]
    if unknown or not codes:
        raise SystemExit(f"error: pass --all or --code from {', '.join(registry)}"
                         + (f" (unknown: {', '.join(unknown)})" if unknown else ""))
    return [registry[c.upper()] for c in dict.fromkeys(codes)]


@dataclass
class IndexReport:
    """State of one index's cached data, shared with ``index_closes``."""

    summary: str
    cutoff: str | None = None
    problems: list[str] = field(default_factory=list)  # any of these fails the run
    notices: list[str] = field(default_factory=list)

    def print(self) -> bool:
        print("\n  ".join([self.summary, *self.problems, *self.notices]))
        return not self.problems


def report_index(entry: dict, root: Path | None = None) -> IndexReport:
    """What the pool holds for one index, without network access."""
    members = constituents(entry)
    pool = load_closes(members, root)
    cutoff = coverage_cutoff(pool)
    day = str(cutoff.date()) if cutoff is not None else None
    report = IndexReport(
        f"{entry['code']}: {len(members)} 只，截止日 {day or '无'}，"
        f"缺文件 {len(pool.missing)}，过期 {len(pool.stale)}，无成交 {len(pool.frozen)}", day)
    status = load_status(root)
    for symbol in pool.missing:
        failed = status.get(symbol, {})
        reason = failed.get("reason") if failed.get("status") == "stale" else None
        report.problems.append(f"缺文件 {symbol}" + (f"：{reason}" if reason else ""))
    report.problems += [
        f"过期 {symbol}：{reason}（保留至 {pool.closes[symbol].last_valid_index().date()}）"
        for symbol, reason in pool.stale.items()]
    dates = pool.closes.index
    if len(dates) and (cutoff is None or cutoff < dates[-1]):
        report.problems.append(f"覆盖率不足：最新日期 {dates[-1].date()} 只有 "
                               f"{coverage(pool).iloc[-1]:.0%} 的成分股有数据")
    for symbol in members:
        if symbol in pool.first and symbol not in pool.stale and pd.isna(pool.closes[symbol].iloc[-1]):
            report.notices.append(
                f"滞后 {symbol}：最后收盘 {pool.closes[symbol].last_valid_index().date()}")
    report.notices += [f"无成交 {symbol}：{since} 之后价格未变（停牌或 Yahoo 停更，请核对）"
                       for symbol, since in pool.frozen.items()]
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("fetch", "refresh the pool"), ("show", "report coverage offline")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--code", action="append", help="registered index code, repeatable")
        cmd.add_argument("--all", action="store_true", help="every registered index")
        cmd.add_argument("--cache-root", type=Path,
                         help=f"default: ${cache_paths.CACHE_DIR_ENV} or "
                              f"{cache_paths.DEFAULT_CACHE_ROOT}")
        if name == "fetch":
            cmd.add_argument("--start", default=DEFAULT_START)
    args = parser.parse_args(argv)
    entries = select_entries(args.code, args.all)
    try:
        symbols = [s for entry in entries for s in constituents(entry)]
    except (OSError, ValueError) as exc:
        raise SystemExit(f"error: 无法读取成分清单：{exc}") from exc

    if args.command == "fetch":
        try:
            result = refresh(symbols, args.cache_root, start=args.start)
        except RefreshLocked as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"更新 {len(result.updated)} 只，失败 {len(result.stale)} 只"
              f"（{len(symbols)} 只次，去重后 {len(set(symbols))} 只）")
    healthy = [report_index(entry, args.cache_root).print() for entry in entries]
    return 0 if all(healthy) else 1


if __name__ == "__main__":
    sys.exit(main())

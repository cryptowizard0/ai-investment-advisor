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
import contextlib
import json
import os
import re
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator
from zoneinfo import ZoneInfo

import pandas as pd

import cache_paths

SKILLS_ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = SKILLS_ROOT / "monitor-market-regime" / "assets" / "index-registry.json"

DEFAULT_START = "2021-01-01"
CHUNK_SIZE = 100
STATUS_NAME = "_status.json"
LOCK_NAME = ".refresh.lock"
COLUMNS = ["close", "volume"]

# A refreshed file may lose a few bars to vendor clean-ups, not whole months.
MIN_ROWS_KEPT = 0.95
MAX_START_SHIFT_DAYS = 30

# Breadth cutoff: the last session on which enough members have a close.
MIN_COVERAGE = 0.95
SUSPENDED_AFTER_SESSIONS = 5

# Yahoo suffix -> (time zone, regular close). Bars of the running session are
# dropped until the close plus a margin for the closing auction and vendor lag.
MARKETS = {
    "": ("America/New_York", time(16, 0)),
    "SS": ("Asia/Shanghai", time(15, 0)),
    "SZ": ("Asia/Shanghai", time(15, 0)),
    "HK": ("Asia/Hong_Kong", time(16, 0)),
}
CLOSE_MARGIN = timedelta(minutes=30)
SYMBOL_RE = re.compile(r"[A-Z0-9][A-Z0-9-]*(\.[A-Z]{1,3})?")

Downloader = Callable[[list[str], str], dict[str, pd.DataFrame]]


class RefreshLocked(RuntimeError):
    """Another refresh is already writing to the same cache root."""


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
    return load_ticker_list(SKILLS_ROOT / entry["constituents_file"])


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


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.chmod(tmp, 0o644)  # mkstemp is owner-only; the cache may be shared
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_status(root: Path | None = None) -> dict[str, dict]:
    path = cache_paths.daily_bars_dir(root) / STATUS_NAME
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


@contextlib.contextmanager
def refresh_lock(root: Path | None = None) -> Iterator[None]:
    """Exclusive, crash-safe lock on a cache root; fails at once when taken."""
    base = root or cache_paths.cache_root()
    base.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:  # Windows: no flock, so do not pretend to be protected
        print("warning: file locking unavailable; do not run two refreshes at once",
              file=sys.stderr)
        yield
        return
    with (base / LOCK_NAME).open("a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RefreshLocked(f"another refresh is writing to {base}") from exc
        yield  # closing the file releases the lock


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


def clean_bars(bars: pd.DataFrame, symbol: str, now: datetime) -> pd.DataFrame:
    """Keep finished sessions with a usable close, in date order."""
    zone, close_at = MARKETS[market_of(symbol)]
    local = now.astimezone(ZoneInfo(zone))
    finished = datetime.combine(local.date(), close_at, local.tzinfo) + CLOSE_MARGIN
    today = pd.Timestamp(local.date())
    index = pd.DatetimeIndex(bars.index).tz_localize(None).normalize()
    bars = bars.set_axis(index, axis=0).sort_index()
    bars = bars[~bars.index.duplicated(keep="last")]
    done = bars.index <= today if local >= finished else bars.index < today
    return bars[done & (bars["close"] > 0)]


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
            now: datetime | None = None) -> RefreshResult:
    """Fetch each distinct symbol and replace its file when the data is sound.

    Symbols missing from a batch are retried once. Batches never mix markets.
    """
    by_market: dict[str, list[str]] = {}
    for symbol in dict.fromkeys(symbols):
        by_market.setdefault(market_of(symbol), []).append(symbol)

    result = RefreshResult()
    with refresh_lock(root):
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
                _write_atomic(status_path, json.dumps(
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
        _write_atomic(bars_path(symbol, root), new.to_csv(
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
    columns, missing, frozen = {}, [], {}
    for symbol in symbols:
        bars = read_bars(symbol, root)
        if bars is None or bars.empty:
            missing.append(symbol)
        else:
            columns[symbol] = bars["close"]
            since = frozen_since(bars.loc[:end])
            if since:
                frozen[symbol] = since
    closes = pd.DataFrame(columns).sort_index().reindex(columns=symbols)
    stale = {s: status[s].get("reason", "") for s in symbols
             if status.get(s, {}).get("status") == "stale" and s not in missing}
    return PoolCloses(closes.loc[start:end], missing, stale, frozen)


def coverage_cutoff(pool: PoolCloses, min_coverage: float = MIN_COVERAGE) -> pd.Timestamp | None:
    """Last session on which at least ``min_coverage`` of members have a close.

    Members not listed yet are not expected to have one. Neither are members
    whose fetch succeeded but whose bars stopped more than
    SUSPENDED_AFTER_SESSIONS sessions earlier: they are suspended. Members with
    a failed fetch or no file always count as missing, so a broken refresh
    holds the cutoff back instead of shrinking the sample unnoticed.
    """
    closes = pool.closes
    has_close = closes.notna()
    listed = has_close.cummax()
    recent = has_close.rolling(SUSPENDED_AFTER_SESSIONS + 1, min_periods=1).max().astype(bool)
    failed = [s for s in closes.columns if s in pool.stale]
    expected = listed & recent
    expected[failed] = listed[failed]
    expected[pool.missing] = True
    coverage = has_close.sum(axis=1) / expected.sum(axis=1).clip(lower=1)
    covered = coverage.index[coverage >= min_coverage]
    return covered[-1] if len(covered) else None


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _select(codes: list[str] | None, everything: bool) -> list[dict]:
    registry = {entry["code"]: entry for entry in load_registry()}
    if everything:
        return list(registry.values())
    unknown = [c for c in codes or [] if c.upper() not in registry]
    if unknown or not codes:
        raise SystemExit(f"error: pass --all or --code from {', '.join(registry)}"
                         + (f" (unknown: {', '.join(unknown)})" if unknown else ""))
    return [registry[c.upper()] for c in dict.fromkeys(codes)]


def _print_index(entry: dict, root: Path | None) -> bool:
    """One summary line per index; False when its data needs attention."""
    members = constituents(entry)
    pool = load_closes(members, root)
    cutoff = coverage_cutoff(pool)
    print(f"{entry['code']}: {len(members)} 只，截止日 {cutoff.date() if cutoff is not None else '无'}，"
          f"缺文件 {len(pool.missing)}，过期 {len(pool.stale)}，无成交 {len(pool.frozen)}")
    for symbol in pool.missing:
        print(f"  缺文件 {symbol}")
    for symbol, reason in pool.stale.items():
        print(f"  过期 {symbol}：{reason}（保留至 {pool.closes[symbol].last_valid_index().date()}）")
    for symbol, since in pool.frozen.items():
        print(f"  无成交 {symbol}：{since} 之后价格未变（停牌或 Yahoo 停更，请核对）")
    return not pool.missing and not pool.stale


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
    entries = _select(args.code, args.all)

    if args.command == "fetch":
        symbols = [s for entry in entries for s in constituents(entry)]
        try:
            result = refresh(symbols, args.cache_root, start=args.start)
        except RefreshLocked as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"更新 {len(result.updated)} 只，失败 {len(result.stale)} 只"
              f"（{len(symbols)} 只次，去重后 {len(set(symbols))} 只）")
    healthy = [_print_index(entry, args.cache_root) for entry in entries]
    return 0 if all(healthy) else 1


if __name__ == "__main__":
    sys.exit(main())

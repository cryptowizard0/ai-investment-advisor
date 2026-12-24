#!/usr/bin/env python3
"""Shared index valuation series: one cache, one percentile definition.

Both monitor-index-cycle and monitor-index-valuation read index-level
valuation multiples (TTM P/E, P/B) from the cache this script maintains and
rank them with ``windowed_percentile`` so the same series, date and window
always give the same percentile in every report.

Cache layout (``index-valuation/`` under the shared root, see ``cache_paths``):

    {CODE}-pe.csv      date,pe
    {CODE}-pb.csv      date,pb
    {CODE}.meta.json   source, caliber, frequency, per-metric coverage

Percentile definition (shared, do not fork):
    share of observations in the window strictly below the value, x 100;
    window = the ``years`` before ``end`` (``years <= 0`` = full history);
    fewer than MIN_OBSERVATIONS observations -> no percentile.

Subcommands:
    fetch   pull StockCheck weekly P/E and P/B for one or more index codes
    import  register a self-built series (e.g. SOX 整体法) into the cache
    show    print current value and 5/10-year percentiles from the cache
"""

from __future__ import annotations

import argparse
import bisect
import csv
import io
import json
import math
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cache_paths  # noqa: E402

MIN_OBSERVATIONS = 20
DAYS_PER_YEAR = 365.25
DEFAULT_CACHE_DIR = cache_paths.index_valuation_dir()
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y")

STOCKCHECK_URL = "https://www.getstockcheck.com/en/index/{symbol}/"
STOCKCHECK_MARKER = "__SSG_CHART__ = "
STOCKCHECK_SYMBOLS = {
    "SOX": "SOX.GI",
    "NDX": "NDX.GI",
    "SPX": "SPX.GI",
    "DJI": "DJI.GI",
    "000688": "000688.SH",
    "000300": "000300.SH",
    "399006": "399006.SZ",
    "HSTECH": "HSTECH.HK",
    "HSI": "HSI.HK",
}
STOCKCHECK_METRICS = ("pe", "pb")
STOCKCHECK_CALIBER = "供应商指数级，聚合公式未公开"

NIKKEI_CODES = frozenset({"N225"})
NIKKEI_DATALOAD_URL = (
    "https://indexes.nikkei.co.jp/en/nkave/statistics/dataload"
    "?list={metric}&year={year}&month={month}"
)
NIKKEI_ARCHIVE_URL = "https://indexes.nikkei.co.jp/en/nkave/archives/data?list={metric}"
NIKKEI_METRIC_MAP = {"pe": "per", "pb": "pbr"}
NIKKEI_CALIBERS = {
    "pe": "日经官方市值加权（Market Cap Basis；预期盈利口径）",
    "pb": "日经官方市值加权（Market Cap Basis）",
}
NIKKEI_HISTORY_YEARS = 11
NIKKEI_MAX_WORKERS = 8
NIKKEI_ROW_RE = re.compile(
    r"<tr>\s*(?:<!--[^>]*-->\s*)?<td>([^<]+)</td>\s*(?:<!--[^>]*-->\s*)?<td>([^<]+)</td>",
    re.S,
)

KNOWN_CODES = tuple(STOCKCHECK_SYMBOLS) + tuple(sorted(NIKKEI_CODES))
USER_AGENT = "Mozilla/5.0 (compatible; index-valuation-cache/1.0)"
RETRY_PAUSES = (5,)
# The source publishes weekly and with a lag, so what counts is when it was last
# asked, not how old its latest observation is.
REFRESH_AFTER_DAYS = 7

METRIC_LABELS = {"pe": "TTM P/E", "pb": "P/B", "ps": "TTM P/S"}


# --------------------------------------------------------------------------
# Series and percentile (shared definition)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Series:
    dates: list[date]
    values: list[float]

    def __post_init__(self) -> None:
        if len(self.dates) != len(self.values):
            raise ValueError("dates and values must have the same length")

    def __len__(self) -> int:
        return len(self.values)

    def latest(self, on_or_before: date | None = None) -> tuple[date, float] | None:
        """Latest observation on or before ``on_or_before`` (default: last)."""
        if not self.dates:
            return None
        if on_or_before is None:
            return self.dates[-1], self.values[-1]
        index = bisect.bisect_right(self.dates, on_or_before) - 1
        if index < 0:
            return None
        return self.dates[index], self.values[index]


def parse_date(value: str) -> date:
    cleaned = value.strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unsupported date: {value!r}")


def percentile_rank(value: float, values: Sequence[float]) -> float:
    """Share of ``values`` strictly below ``value``, in percent."""
    if not values:
        raise ValueError("cannot rank against an empty sample")
    return sum(1 for item in values if item < value) / len(values) * 100.0


def percentile_value(values: Sequence[float], pct: float) -> float:
    """Empirical quantile aligned with ``percentile_rank`` (strictly-below share)."""
    if not values:
        raise ValueError("cannot compute quantile of an empty sample")
    if not 0.0 <= pct <= 100.0:
        raise ValueError(f"percentile must be between 0 and 100, got {pct}")
    ordered = sorted(values)
    if pct == 0.0:
        return ordered[0]
    if pct == 100.0:
        return ordered[-1]
    idx = min(math.floor(pct / 100.0 * len(ordered)), len(ordered) - 1)
    return ordered[idx]


def windowed_quantiles(
    series: Series,
    end: date,
    years: float,
    percentiles: Sequence[float] = (25.0, 50.0, 75.0),
    include_end: bool = True,
) -> dict[float, float] | None:
    """Empirical quantiles in the trailing window (None if fewer than MIN_OBSERVATIONS)."""
    _, values = window_values(series, end, years, include_end)
    if len(values) < MIN_OBSERVATIONS:
        return None
    return {p: percentile_value(values, p) for p in percentiles}


def window_start(end: date, years: float) -> date | None:
    """Nominal first day of a trailing ``years`` window (None = full history)."""
    if years <= 0:
        return None
    return end - timedelta(days=round(years * DAYS_PER_YEAR))


def window_values(series: Series, end: date, years: float,
                  include_end: bool = True) -> tuple[list[date], list[float]]:
    """Observations in the trailing window ending at ``end``.

    ``include_end`` keeps an observation dated exactly ``end`` (use True for
    "where is the latest reading", False for "what was known before ``end``").
    """
    start = window_start(end, years)
    lo = 0 if start is None else bisect.bisect_left(series.dates, start)
    hi = (bisect.bisect_right if include_end else bisect.bisect_left)(series.dates, end)
    return series.dates[lo:hi], series.values[lo:hi]


@dataclass(frozen=True)
class Ranked:
    percentile: float
    window_start: date  # first observation actually used
    observations: int
    truncated: bool  # sample is shorter than the requested window


def windowed_percentile(value: float, series: Series, end: date, years: float,
                        include_end: bool = True) -> Ranked | None:
    """Percentile of ``value`` within the trailing window (None if too short)."""
    dates, values = window_values(series, end, years, include_end)
    if len(values) < MIN_OBSERVATIONS:
        return None
    nominal = window_start(end, years)
    truncated = nominal is not None and series.dates[0] > nominal
    return Ranked(percentile_rank(value, values), dates[0], len(values), truncated)


def window_label(years: float, ranked: Ranked | None = None) -> str:
    """Human label: '10 年', '全样本', or 'YYYY 年以来' when the sample is short."""
    if years <= 0:
        return "全样本"
    if ranked is not None and ranked.truncated:
        return f"{ranked.window_start.year} 年以来"
    return f"{years:g} 年"


# --------------------------------------------------------------------------
# CSV / metadata I/O
# --------------------------------------------------------------------------


def load_series(path: Path, column: str | None = None,
                as_of: date | None = None) -> Series:
    """Load ``date,<value>`` CSV; ``column`` defaults to the first non-date column.

    Blank, non-numeric-placeholder and non-positive values are skipped (a
    negative or missing multiple is not a valuation reading).
    """
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError(f"{path}: CSV has no header")
        names = {name.strip().casefold(): name for name in reader.fieldnames}
        if "date" not in names:
            raise ValueError(f"{path}: missing 'date' column")
        date_key = names["date"]
        if column is None:
            candidates = [n for n in reader.fieldnames if n != date_key]
            if not candidates:
                raise ValueError(f"{path}: no value column")
            value_key = candidates[0]
        else:
            try:
                value_key = names[column.strip().casefold()]
            except KeyError as exc:
                raise ValueError(
                    f"{path}: missing column {column!r}; available: "
                    f"{', '.join(reader.fieldnames)}"
                ) from exc
        rows: dict[date, float] = {}
        for line_number, row in enumerate(reader, start=2):
            raw = (row.get(value_key) or "").strip()
            if not raw or raw.casefold() in {"none", "null", "nan", "-", "—"}:
                continue
            try:
                value = float(raw.replace(",", ""))
                day = parse_date(row[date_key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path}: invalid row {line_number}: {exc}") from exc
            if value <= 0:
                continue
            if as_of is not None and day > as_of:
                continue
            rows[day] = value
    ordered = sorted(rows.items())
    return Series([d for d, _ in ordered], [v for _, v in ordered])


def write_series(path: Path, series: Series, column: str) -> None:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["date", column])
    for day, value in zip(series.dates, series.values):
        writer.writerow([day.isoformat(), f"{value:g}"])
    cache_paths.write_atomic(path, buffer.getvalue())


def merge_series(old: Series | None, new: Series) -> Series:
    """Union by date; ``new`` wins on overlapping dates (vendor revisions)."""
    merged: dict[date, float] = {}
    if old is not None:
        merged.update(zip(old.dates, old.values))
    merged.update(zip(new.dates, new.values))
    ordered = sorted(merged.items())
    return Series([d for d, _ in ordered], [v for _, v in ordered])


def series_path(cache_dir: Path, code: str, metric: str) -> Path:
    return cache_dir / f"{code.upper()}-{metric.lower()}.csv"


def meta_path(cache_dir: Path, code: str) -> Path:
    return cache_dir / f"{code.upper()}.meta.json"


def read_meta(path: Path) -> dict:
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path}: invalid JSON: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError(f"{path}: not a JSON object")
    return meta


def meta_for_series_file(path: Path) -> dict | None:
    """Metadata next to a cache file named ``{CODE}-{metric}.csv`` (None if absent)."""
    stem = path.stem
    if "-" not in stem:
        return None
    code = stem.rsplit("-", 1)[0]
    candidate = path.with_name(f"{code}.meta.json")
    if not candidate.exists():
        return None
    return read_meta(candidate)


def update_meta(cache_dir: Path, code: str, metric: str, series: Series, *,
                source: str, caliber: str, frequency: str, url: str | None = None) -> dict:
    path = meta_path(cache_dir, code)
    meta = read_meta(path) if path.exists() else {}
    meta["code"] = code.upper()
    metrics = meta.setdefault("metrics", {})
    metrics[metric.lower()] = {
        "label": METRIC_LABELS.get(metric.lower(), metric),
        "source": source,
        "caliber": caliber,
        "frequency": frequency,
        "url": url,
        "start": series.dates[0].isoformat() if series.dates else None,
        "end": series.dates[-1].isoformat() if series.dates else None,
        "observations": len(series),
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    cache_paths.write_atomic(path, json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
    return meta


def describe_source(meta: dict | None, metric: str) -> str | None:
    """'source（caliber，截至 end）' for report headers, from cache metadata."""
    if not meta:
        return None
    info = (meta.get("metrics") or {}).get(metric.lower())
    if not info:
        return None
    return f"{info['source']}（{info['caliber']}；{info['frequency']}，截至 {info['end']}）"


# --------------------------------------------------------------------------
# StockCheck
# --------------------------------------------------------------------------


def parse_stockcheck(html: str) -> dict[str, Series]:
    """Extract weekly P/E and P/B from a StockCheck index page.

    The page embeds ``__SSG_CHART__ = {"3Y": {...}, ..., "20Y": {...}}``; each
    window has ``dates`` plus per-metric arrays (nulls before coverage). The
    longest window is used.
    """
    start = html.find(STOCKCHECK_MARKER)
    if start < 0:
        raise ValueError("StockCheck page has no __SSG_CHART__ payload")
    payload, _ = json.JSONDecoder().raw_decode(html[start + len(STOCKCHECK_MARKER):])
    windows = [w for w in payload.values() if isinstance(w, dict) and w.get("dates")]
    if not windows:
        raise ValueError("StockCheck chart payload has no dated window")
    longest = max(windows, key=lambda w: len(w["dates"]))
    out: dict[str, Series] = {}
    for metric in STOCKCHECK_METRICS:
        values = longest.get(metric)
        if not isinstance(values, list):
            continue
        pairs = [
            (parse_date(day), float(v))
            for day, v in zip(longest["dates"], values)
            if v is not None and float(v) > 0
        ]
        pairs.sort()
        out[metric] = Series([d for d, _ in pairs], [v for _, v in pairs])
    if not out:
        raise ValueError("StockCheck chart payload has no P/E or P/B arrays")
    return out


def fetch_stockcheck_html(symbol: str, timeout: float = 30.0) -> str:
    url = STOCKCHECK_URL.format(symbol=symbol)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except OSError as exc:
        raise RuntimeError(f"StockCheck fetch failed for {symbol}: {exc}") from exc


# --------------------------------------------------------------------------
# Nikkei Indexes official PER / PBR (Market Cap Basis, daily)
# --------------------------------------------------------------------------


def parse_nikkei_valuation(html: str) -> Series:
    """Extract daily Market Cap Basis PER or PBR from a Nikkei dataload fragment."""
    rows: dict[date, float] = {}
    for raw_day, raw_val in NIKKEI_ROW_RE.findall(html):
        val_text = raw_val.strip().replace(",", "")
        if not val_text or val_text in {"-", "—", "N/A"}:
            continue
        try:
            day = datetime.strptime(raw_day.strip(), "%b/%d/%Y").date()
            value = float(val_text)
        except ValueError:
            continue
        if value > 0:
            rows[day] = value
    ordered = sorted(rows.items())
    return Series([d for d, _ in ordered], [v for _, v in ordered])


def fetch_nikkei_month(metric_list: str, year: int, month: int,
                       timeout: float = 20.0) -> str:
    url = NIKKEI_DATALOAD_URL.format(metric=metric_list, year=year, month=month)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="replace")
    except OSError as exc:
        raise RuntimeError(
            f"Nikkei fetch failed for {metric_list} {year}-{month:02d}: {exc}"
        ) from exc


def _month_range(start_year: int, start_month: int,
                 end_year: int, end_month: int) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = start_year, start_month
    while (year, month) <= (end_year, end_month):
        months.append((year, month))
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1
    return months


def _nikkei_months(existing_end: date | None, now: datetime) -> list[tuple[int, int]]:
    end = now.astimezone(timezone.utc).date()
    if existing_end is not None and existing_end <= end:
        return _month_range(existing_end.year, existing_end.month, end.year, end.month)
    return _month_range(end.year - NIKKEI_HISTORY_YEARS, 1, end.year, end.month)


def _fetch_nikkei_series(
    metric: str,
    months: list[tuple[int, int]],
    fetch_month: Callable[[str, int, int], str],
) -> Series:
    metric_list = NIKKEI_METRIC_MAP[metric]

    def one(ym: tuple[int, int]) -> Series:
        year, month = ym
        last_exc: Exception | None = None
        for pause in (0, *RETRY_PAUSES):
            time.sleep(pause)
            try:
                return parse_nikkei_valuation(fetch_month(metric_list, year, month))
            except Exception as exc:
                last_exc = exc
        raise RuntimeError(f"{year}-{month:02d} 抓取出错：{type(last_exc).__name__}: {last_exc}")

    if len(months) <= 1:
        parts = [one(ym) for ym in months]
    else:
        workers = min(NIKKEI_MAX_WORKERS, len(months))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            parts = list(pool.map(one, months))

    merged: dict[date, float] = {}
    for part in parts:
        merged.update(zip(part.dates, part.values))
    ordered = sorted(merged.items())
    return Series([d for d, _ in ordered], [v for _, v in ordered])


def _refresh_nikkei(
    cache_dir: Path,
    code: str,
    metrics: list[str],
    now: datetime,
    fetch_month: Callable[[str, int, int], str],
) -> list[str]:
    reasons: list[str] = []
    for metric in metrics:
        label = METRIC_LABELS[metric]
        caliber = NIKKEI_CALIBERS[metric]
        info = metric_info(cache_dir, code, metric)
        existing_end: date | None = None
        if info.get("caliber") == caliber and info.get("end"):
            existing_end = date.fromisoformat(info["end"])
        months = _nikkei_months(existing_end, now)
        try:
            fresh = _fetch_nikkei_series(metric, months, fetch_month)
        except Exception as exc:
            reasons.append(f"{label} 抓取出错：{type(exc).__name__}: {exc}")
            continue
        if not fresh:
            reasons.append(f"{label} 返回为空")
        elif (info.get("caliber") == caliber
              and fresh.dates[-1].isoformat() < (info.get("end") or "")):
            reasons.append(f"{label} 最新日期倒退（{info['end']} → {fresh.dates[-1]}）")
        else:
            try:
                store(
                    cache_dir, code, metric, fresh,
                    source="Nikkei Indexes",
                    caliber=caliber,
                    frequency="日度",
                    url=NIKKEI_ARCHIVE_URL.format(metric=NIKKEI_METRIC_MAP[metric]),
                )
            except ValueError as exc:
                reasons.append(f"{label} 未写入：{exc}")
    return reasons


def store(cache_dir: Path, code: str, metric: str, fresh: Series, *, source: str,
          caliber: str, frequency: str, url: str | None) -> Series:
    path = series_path(cache_dir, code, metric)
    old = load_series(path, metric) if path.exists() else None
    if old is not None:
        old_meta = (meta_for_series_file(path) or {}).get("metrics", {}).get(metric, {})
        if old_meta and old_meta.get("caliber") != caliber:
            raise ValueError(
                f"{path} holds caliber {old_meta.get('caliber')!r}; refusing to merge "
                f"{caliber!r} into it. Move the old file aside first."
            )
    merged = merge_series(old, fresh)
    write_series(path, merged, metric)
    update_meta(cache_dir, code, metric, merged, source=source, caliber=caliber,
                frequency=frequency, url=url)
    return merged


# --------------------------------------------------------------------------
# Refreshing
# --------------------------------------------------------------------------


@dataclass
class RefreshResult:
    updated: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # asked less than a week ago
    stale: dict[str, list[str]] = field(default_factory=dict)  # code -> reasons


def metric_info(cache_dir: Path, code: str, metric: str) -> dict:
    """Metadata of one cached series ({} when the series is not there)."""
    path = series_path(cache_dir, code, metric)
    if not path.exists():
        return {}
    return ((meta_for_series_file(path) or {}).get("metrics") or {}).get(metric) or {}


def is_due(info: dict, now: datetime) -> bool:
    """Whole days, so that a weekly job starting a few seconds early is not skipped."""
    if not info.get("updated_at"):
        return True
    updated = datetime.fromisoformat(info["updated_at"]).astimezone(timezone.utc)
    return (now.astimezone(timezone.utc).date() - updated.date()).days >= REFRESH_AFTER_DAYS


def refresh(codes: Iterable[str], cache_dir: Path, *, force: bool = False,
            symbols: dict[str, str] | None = None,
            fetch: Callable[[str], str] | None = None,
            fetch_nikkei: Callable[[str, int, int], str] | None = None,
            now: datetime | None = None, locked: bool = False) -> RefreshResult:
    """Fetch P/E and P/B of each index unless that was done within the last week.

    A series that cannot be refreshed keeps its file and its old ``updated_at``,
    so the next run tries again. Unreadable metadata only fails its own index.
    ``locked`` means the caller already holds the refresh lock of ``cache_dir``.
    """
    symbols = STOCKCHECK_SYMBOLS if symbols is None else symbols
    fetch = fetch or fetch_stockcheck_html
    fetch_nikkei = fetch_nikkei or fetch_nikkei_month
    now = now or datetime.now(timezone.utc)
    result = RefreshResult()
    with cache_paths.refresh_lock(cache_dir, held=locked):  # storing is read-then-write
        for code in dict.fromkeys(c.upper() for c in codes):
            try:
                infos = {m: metric_info(cache_dir, code, m) for m in STOCKCHECK_METRICS}
            except ValueError as exc:
                result.stale[code] = [f"元数据无法读取：{exc}"]
                continue
            due = [m for m, info in infos.items() if force or is_due(info, now)]
            if not due:
                result.skipped.append(code)
                continue
            if code in NIKKEI_CODES and code not in symbols:
                reasons = _refresh_nikkei(cache_dir, code, due, now, fetch_nikkei)
            else:
                reasons = _refresh_code(cache_dir, code, symbols.get(code), due, fetch)
            if reasons:
                result.stale[code] = reasons
            else:
                result.updated.append(code)
    return result


def _refresh_code(cache_dir: Path, code: str, symbol: str | None, metrics: list[str],
                  fetch: Callable[[str], str]) -> list[str]:
    """Store the wanted metrics; returns why any of them could not be refreshed."""
    if symbol is None:
        return ["没有登记 StockCheck 代码"]
    for pause in (0, *RETRY_PAUSES):
        time.sleep(pause)
        try:
            parsed, error = parse_stockcheck(fetch(symbol)), None
            break
        except Exception as exc:  # vendor/network errors vary; the other indices go on
            parsed, error = {}, f"抓取出错：{type(exc).__name__}: {exc}"
    if error:
        return [error]
    reasons = []
    for metric in metrics:
        label, fresh = METRIC_LABELS[metric], parsed.get(metric)
        info = metric_info(cache_dir, code, metric)
        if not fresh:
            reasons.append(f"{label} 返回为空")
        elif (info.get("caliber") == STOCKCHECK_CALIBER
              and fresh.dates[-1].isoformat() < (info.get("end") or "")):
            reasons.append(f"{label} 最新日期倒退（{info['end']} → {fresh.dates[-1]}）")
        else:
            try:
                store(cache_dir, code, metric, fresh, source="StockCheck",
                      caliber=STOCKCHECK_CALIBER, frequency="周度",
                      url=STOCKCHECK_URL.format(symbol=symbol))
            except ValueError as exc:  # another caliber, or an unreadable old file
                reasons.append(f"{label} 未写入：{exc}")
    return reasons


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def cmd_fetch(args: argparse.Namespace) -> int:
    cache_dir = Path(args.cache_dir)
    symbols = {args.code[0].upper(): args.symbol} if args.symbol else STOCKCHECK_SYMBOLS
    for code in args.code:
        upper = code.upper()
        if upper not in symbols and (args.symbol or upper not in NIKKEI_CODES):
            raise SystemExit(
                f"error: no valuation source known for {code}; pass --symbol for StockCheck "
                f"(known: {', '.join(sorted(KNOWN_CODES))})"
            )
    result = refresh(args.code, cache_dir, force=True, symbols=symbols)
    for code in result.updated:
        for metric in STOCKCHECK_METRICS:
            info = metric_info(cache_dir, code, metric)
            print(f"{code} {metric}: {info['observations']} obs {info['start']} -> {info['end']} "
                  f"-> {series_path(cache_dir, code, metric)}")
    for code, reasons in result.stale.items():
        print(f"error: {code}: {'；'.join(reasons)}", file=sys.stderr)
    return 1 if result.stale else 0


def cmd_import(args: argparse.Namespace) -> int:
    cache_dir = Path(args.cache_dir)
    fresh = load_series(Path(args.file), args.value_column)
    if not len(fresh):
        raise SystemExit(f"error: no positive values in {args.file}")
    with cache_paths.refresh_lock(cache_dir):  # merge is read-then-write
        merged = store(cache_dir, args.code, args.metric, fresh, source=args.source,
                       caliber=args.caliber, frequency=args.frequency, url=None)
    print(f"{args.code.upper()} {args.metric}: {len(merged)} obs -> "
          f"{series_path(cache_dir, args.code, args.metric)}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    cache_dir = Path(args.cache_dir)
    as_of = parse_date(args.as_of) if args.as_of else None
    years = [float(y) for y in args.years.split(",") if y.strip()]
    for code in args.code:
        for metric in args.metric.split(","):
            path = series_path(cache_dir, code, metric)
            if not path.exists():
                print(f"{code.upper()} {metric}: no cache at {path}")
                continue
            series = load_series(path, metric, as_of=as_of)
            latest = series.latest()
            if latest is None:
                print(f"{code.upper()} {metric}: empty")
                continue
            day, value = latest
            cells = []
            for y in years:
                ranked = windowed_percentile(value, series, day, y)
                label = window_label(y, ranked)
                cells.append(f"{label} {ranked.percentile:.1f}%" if ranked else f"{label} 样本不足")
            print(f"{code.upper()} {METRIC_LABELS.get(metric, metric)} {value:g} ({day}): "
                  + "；".join(cells))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="fetch index P/E and P/B (StockCheck / Nikkei)")
    fetch.add_argument("--code", action="append", required=True,
                       help=f"index code, repeatable ({', '.join(KNOWN_CODES)})")
    fetch.add_argument("--symbol", help="override StockCheck symbol (single --code only)")
    fetch.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR))
    fetch.set_defaults(func=cmd_fetch)

    imp = sub.add_parser("import", help="register a self-built series in the cache")
    imp.add_argument("--code", required=True)
    imp.add_argument("--metric", required=True, choices=sorted(METRIC_LABELS))
    imp.add_argument("--file", required=True, help="CSV with a date column")
    imp.add_argument("--value-column", help="value column (default: first non-date)")
    imp.add_argument("--source", required=True)
    imp.add_argument("--caliber", required=True, help="e.g. 整体法（Σ市值 ÷ Σ净利润）")
    imp.add_argument("--frequency", default="周度")
    imp.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR))
    imp.set_defaults(func=cmd_import)

    show = sub.add_parser("show", help="current value and trailing percentiles")
    show.add_argument("--code", action="append", required=True)
    show.add_argument("--metric", default="pe", help="comma list, e.g. pe,pb")
    show.add_argument("--years", default="10", help="comma list of window years; 0 = full (default: 10)")
    show.add_argument("--as-of", help="YYYY-MM-DD")
    show.add_argument("--cache-dir", default=str(DEFAULT_CACHE_DIR))
    show.set_defaults(func=cmd_show)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "fetch" and args.symbol and len(args.code) > 1:
        raise SystemExit("error: --symbol applies to a single --code")
    try:
        return args.func(args)
    except cache_paths.RefreshLocked as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

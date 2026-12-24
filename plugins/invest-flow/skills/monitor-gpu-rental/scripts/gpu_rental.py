#!/usr/bin/env python3
"""Fetch, cache and read GPU rental price indices (USD per GPU-hour).

Two public daily indices feed one local cache:

* Silicon Data: about 30 daily readings per GPU, server-rendered in HTML tables.
* Ornn OCPI: about 3 months of daily settles, served as JSON without a key.

The cache keeps every reading ever fetched, so history grows with each run.
The two sources use different baskets: never splice them into one series.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, NamedTuple
from urllib.parse import quote

DEFAULT_CACHE = Path("output/cache/market-data/gpu-rental/series.csv")
FIELDS = ("date", "source", "gpu", "tier", "price", "url")
GPUS = ("H100", "H200", "B200", "B300")
SOURCES = {"silicondata": "Silicon Data", "ornn": "Ornn"}
SD_BASE = "https://www.silicondata.com/products/silicon-index"
ORNN_HISTORY = "https://data.ornn.com/api/public-index/gpu/{}/index-history"
ORNN_NAMES = {"H100": "H100 SXM", "H200": "H200", "B200": "B200", "B300": "B300"}

WEEK_FLAT = 1.0        # |7-day change| below this is noise, in percent
TREND_FLAT = 3.0       # |4-week change| below this is sideways, in percent
MAX_GAP_DAYS = 3       # how far a comparison reading may sit from its target date
SMOOTH_DAYS = 7        # Ornn settles jump up to 8% a day, so compare 7-day means
SMOOTH_MIN_OBS = 5
TREND_DAYS = 28
YEAR_TOLERANCE = 30
FRESH_DAYS = 7         # an index older than this gives no trend
SPLIT_MIN = 2          # GPUs on which the two indices move in opposite directions
MAJORITY = 3           # GPUs that must agree before the market gets a direction
PRICE_RANGE = (0.05, 200.0)

ROW_RE = re.compile(
    r'<tr[^>]*>\s*<th[^>]*>\s*([A-Z][a-z]{2} \d{1,2}, \d{4})\s*</th>\s*'
    r"<td[^>]*>\s*\$?([\d.]+)\s*</td>\s*</tr>")


class Reading(NamedTuple):
    day: date
    source: str
    gpu: str
    tier: str
    price: float
    url: str

    @property
    def key(self) -> tuple[date, str, str, str]:
        return (self.day, self.source, self.gpu, self.tier)


# ------------------------------------------------------------------- parsing

def check_price(value: Any, context: str) -> float:
    price = float(value)
    if not PRICE_RANGE[0] <= price <= PRICE_RANGE[1]:
        raise ValueError(f"{context}: implausible price {price}")
    return price


def parse_day(value: Any) -> date:
    """Strict YYYY-MM-DD: fromisoformat alone also takes 20261224 and 2026-W52-4, which break text sorting."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(f"not a YYYY-MM-DD date: {value!r}")
    return date.fromisoformat(value)


def parse_silicondata_page(text: str, gpu: str, url: str) -> list[Reading]:
    """Read the one daily table on a GPU's own page.

    The page also carries stale FAQ prices and "7D" badges that really span four
    weeks, so nothing outside the table is used.
    """
    tables = [t for t in re.findall(r"<table[\s\S]*?</table>", text) if ROW_RE.search(t)]
    if len(tables) != 1:
        raise ValueError(f"Silicon Data {gpu}: expected 1 daily table, found {len(tables)}")
    table = re.sub(r"<!--.*?-->", "", tables[0])
    if gpu not in table and f"{gpu} Rental Price Index" not in text:
        raise ValueError(f"Silicon Data {gpu}: page does not name {gpu}")
    rows = [
        Reading(datetime.strptime(day, "%b %d, %Y").date(), "silicondata", gpu, "neocloud",
                check_price(price, f"Silicon Data {gpu} {day}"), url)
        for day, price in ROW_RE.findall(table)
    ]
    if len({r.day for r in rows}) != len(rows):
        raise ValueError(f"Silicon Data {gpu}: duplicate dates in the daily table")
    return rows


def parse_silicondata_hyperscaler(text: str, url: str) -> Reading:
    """Read the latest H100 hyperscaler value from the all-indices table."""
    plain = re.sub(r"<(script|style)[\s\S]*?</\1>", "", text)
    plain = re.sub(r"<!--.*?-->", "", plain)
    plain = re.sub(r"\s*(?:<[^>]+>\s*)+", "|", plain)
    match = re.search(
        r"GPU rental · hyperscaler\|.{0,80}?as of\|?\s*([A-Z][a-z]{2} \d{1,2}, \d{4})"
        r".{0,60}?H100 Hyperscaler Index\|[^$]{0,40}\$([\d.]+)", plain, re.S)
    if not match:
        raise ValueError("Silicon Data: H100 hyperscaler row not found")
    return Reading(datetime.strptime(match[1], "%b %d, %Y").date(), "silicondata", "H100",
                   "hyperscaler", check_price(match[2], "H100 hyperscaler"), url)


def parse_ornn_history(payload: dict[str, Any], gpu: str, url: str) -> list[Reading]:
    if not payload.get("success") or payload.get("gpu_type") != ORNN_NAMES[gpu]:
        raise ValueError(f"Ornn {gpu}: unexpected response for {payload.get('gpu_type')!r}")
    rows = [
        # Settles are stamped midnight New York time, so the UTC date is the settle date.
        Reading(date.fromisoformat(row["timestamp"][:10]), "ornn", gpu, "neocloud",
                check_price(row["index_value"], f"Ornn {gpu} {row['timestamp']}"), url)
        for row in payload.get("data") or []
    ]
    if not rows:
        raise ValueError(f"Ornn {gpu}: empty history")
    return rows


# --------------------------------------------------------------------- cache

def load_cache(path: Path) -> list[Reading]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return [
            Reading(date.fromisoformat(r["date"]), r["source"], r["gpu"], r["tier"],
                    float(r["price"]), r["url"])
            for r in csv.DictReader(handle)
        ]


def save_cache(path: Path, readings: Iterable[Reading]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(readings, key=lambda r: (r.source, r.gpu, r.tier, r.day))
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False,
                                     dir=path.parent, suffix=".tmp") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(FIELDS)
        for r in ordered:
            writer.writerow((r.day.isoformat(), r.source, r.gpu, r.tier, f"{r.price:g}", r.url))
    os.replace(handle.name, path)


def merge(old: list[Reading], new: list[Reading]) -> tuple[list[Reading], int, int]:
    """Return (merged, added, revised); a fresh reading replaces a cached one."""
    merged = {r.key: r for r in old}
    added = revised = 0
    for r in new:
        previous = merged.get(r.key)
        added += previous is None
        revised += previous is not None and previous.price != r.price
        merged[r.key] = r
    return list(merged.values()), added, revised


# ------------------------------------------------------------------ analysis

Series = list[tuple[date, float]]


def series(readings: Iterable[Reading], source: str, gpu: str, tier: str = "neocloud",
           as_of: date | None = None) -> Series:
    return sorted((r.day, r.price) for r in readings
                  if (r.source, r.gpu, r.tier) == (source, gpu, tier)
                  and (as_of is None or r.day <= as_of))


def value_near(points: Series, target: date, tolerance: int = MAX_GAP_DAYS) -> tuple[date, float] | None:
    near = [p for p in points if abs((p[0] - target).days) <= tolerance]
    return min(near, key=lambda p: (abs((p[0] - target).days), p[0])) if near else None


def pct(new: float, old: float) -> float:
    return (new / old - 1) * 100


def change(points: Series, days: int) -> float | None:
    if not points:
        return None
    base = value_near(points[:-1], points[-1][0] - timedelta(days=days))
    return pct(points[-1][1], base[1]) if base else None


def window_mean(points: Series, end: date) -> float | None:
    window = [v for d, v in points if end - timedelta(days=SMOOTH_DAYS) < d <= end]
    return sum(window) / len(window) if len(window) >= SMOOTH_MIN_OBS else None


def smoothed_change(points: Series, days: int) -> float | None:
    if not points:
        return None
    end = points[-1][0]
    now, then = window_mean(points, end), window_mean(points, end - timedelta(days=days))
    return pct(now, then) if now and then else None


def trend_change(points: Series, source: str) -> float | None:
    return (smoothed_change if source == "ornn" else change)(points, TREND_DAYS)


def indexed(points: Series, source: str) -> list[list[Any]]:
    """Rebase the trend window to 100, so the last point equals trend_change + 100."""
    if trend_change(points, source) is None:
        return []
    end = points[-1][0]
    start = end - timedelta(days=TREND_DAYS)
    if source == "ornn":
        days = [start] + [d for d, _ in points if d > start]
        levels = [(d, window_mean(points, d)) for d in days]
    else:
        base = value_near(points[:-1], start)
        levels = [base] + [(d, v) for d, v in points if d > base[0]]
    levels = [(d, v) for d, v in levels if v]
    return [[d.isoformat(), round(v / levels[0][1] * 100, 2)] for d, v in levels]


def direction(value: float | None, flat: float) -> str | None:
    if value is None:
        return None
    return "up" if value >= flat else "down" if value <= -flat else "flat"


def agreement(a: str | None, b: str | None) -> str:
    if a is None or b is None:
        return "unknown"
    if a == b:
        return "same"
    return "opposite" if {a, b} == {"up", "down"} else "partial"


def market_state(gpus: list[dict[str, Any]]) -> dict[str, Any]:
    trends = [g["trend"] for g in gpus if g["trend"]]
    weeks = [g["week_dir"] for g in gpus if g["week_dir"]]
    conflicts = [g["gpu"] for g in gpus if g["agreement"] == "opposite"]
    if len(trends) < MAJORITY:
        code = "unknown"
    elif len(conflicts) >= SPLIT_MIN:
        # One index alone must not decide the direction when the other disagrees.
        code = "split"
    elif trends.count("up") >= MAJORITY:
        code = "tight"
    elif trends.count("down") >= MAJORITY:
        code = "loose"
    elif trends.count("flat") >= MAJORITY:
        code = "steady"
    else:
        code = "mixed"
    stalled = bool(weeks) and ((code == "tight" and "up" not in weeks)
                               or (code == "loose" and "down" not in weeks))
    return {"code": code, "stalled": stalled, "conflicts": conflicts}


def summarize(readings: list[Reading], as_of: date) -> dict[str, Any]:
    """Compute every number the report shows from cached readings up to as_of."""
    def fresh_trend(source: str, gpu: str) -> float | None:
        points = series(readings, source, gpu, as_of=as_of)
        if not points or (as_of - points[-1][0]).days > FRESH_DAYS:
            return None  # an outdated index must not confirm or contradict the other
        return trend_change(points, source)

    trends = {s: {g: fresh_trend(s, g) for g in GPUS} for s in SOURCES}
    usable = {s: sum(v is not None for v in trends[s].values()) for s in SOURCES}
    primary = "silicondata" if usable["silicondata"] >= MAJORITY or not usable["ornn"] else "ornn"
    other = "ornn" if primary == "silicondata" else "silicondata"
    gpus = []
    for gpu in GPUS:
        main = series(readings, primary, gpu, as_of=as_of)
        check = series(readings, other, gpu, as_of=as_of)
        if not main:
            continue
        year = value_near(main, main[-1][0] - timedelta(days=365), YEAR_TOLERANCE)
        week = change(main, 7) if primary == "silicondata" else smoothed_change(main, 7)
        trend = direction(trends[primary][gpu], TREND_FLAT)
        check_trend = direction(trends[other][gpu], TREND_FLAT)
        gpus.append({
            "gpu": gpu, "price": main[-1][1], "date": main[-1][0].isoformat(),
            "week": week, "week_dir": direction(week, WEEK_FLAT),
            "month": trends[primary][gpu], "trend": trend,
            "year": None if not year else {
                "date": year[0].isoformat(), "price": year[1], "change": pct(main[-1][1], year[1])},
            "check_price": check[-1][1] if check else None,
            "check_date": check[-1][0].isoformat() if check else None,
            "check_month": trends[other][gpu], "check_trend": check_trend,
            "agreement": agreement(trend, check_trend),
            "indexed": {s: indexed(points, s) if trends[s][gpu] is not None else []
                        for s, points in ((primary, main), (other, check))},
        })
    price = {g["gpu"]: g["price"] for g in gpus}
    hyper = series(readings, "silicondata", "H100", "hyperscaler", as_of)
    ratios = {
        "b200_h100": price["B200"] / price["H100"] if {"B200", "H100"} <= price.keys() else None,
        "h200_premium": pct(price["H200"], price["H100"]) if {"H200", "H100"} <= price.keys() else None,
        "hyperscaler_h100": None,
    }
    if hyper and primary == "silicondata" and "H100" in price:
        base = value_near(series(readings, "silicondata", "H100", as_of=as_of), hyper[-1][0])
        if base:
            ratios["hyperscaler_h100"] = hyper[-1][1] / base[1]
    return {
        "as_of": max((g["date"] for g in gpus), default=None),
        "oldest": min((g["date"] for g in gpus), default=None),
        "primary": primary, "check": other, "gpus": gpus, "ratios": ratios,
        "state": market_state(gpus),
    }


# ----------------------------------------------------------------------- CLI

def fetch_all() -> tuple[list[Reading], list[str]]:
    import requests

    session = requests.Session()
    session.headers["User-Agent"] = "Mozilla/5.0 (compatible; gpu-rental-monitor)"

    def get(url: str) -> Any:
        response = session.get(url, timeout=30)
        response.raise_for_status()
        return response

    jobs: list[tuple[str, Any]] = []
    for gpu in GPUS:
        sd_url = f"{SD_BASE}/{gpu.lower()}"
        ornn_url = ORNN_HISTORY.format(quote(ORNN_NAMES[gpu]))
        jobs.append((f"Silicon Data {gpu}",
                     lambda u=sd_url, g=gpu: parse_silicondata_page(get(u).text, g, u)))
        jobs.append((f"Ornn {gpu}",
                     lambda u=ornn_url, g=gpu: parse_ornn_history(get(u).json(), g, u)))
    jobs.append(("Silicon Data H100 hyperscaler",
                 lambda: [parse_silicondata_hyperscaler(get(SD_BASE).text, SD_BASE)]))
    readings: list[Reading] = []
    failures: list[str] = []
    for label, job in jobs:
        try:
            readings.extend(job())
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            failures.append(f"{label}: {exc}")
    return readings, failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("fetch", help="download both indices and merge them into the cache")
    show = sub.add_parser("show", help="print the computed summary as JSON")
    show.add_argument("--as-of", type=date.fromisoformat, default=date.today())
    add = sub.add_parser("add", help="add one published historical reading, e.g. a year-ago value")
    add.add_argument("--source", choices=SOURCES, required=True)
    add.add_argument("--gpu", choices=GPUS, required=True)
    add.add_argument("--date", type=date.fromisoformat, required=True)
    add.add_argument("--price", type=float, required=True)
    add.add_argument("--url", required=True)
    args = parser.parse_args(argv)

    cached = load_cache(args.cache)
    if args.command == "show":
        if not cached:
            print(f"缓存为空：{args.cache}，请先运行 fetch", file=sys.stderr)
            return 1
        print(json.dumps(summarize(cached, args.as_of), ensure_ascii=False, indent=2))
        return 0
    if args.command == "add":
        if not re.match(r"https?://", args.url):
            parser.error("--url 必须是 http(s) 链接")
        new, failures = [Reading(args.date, args.source, args.gpu, "neocloud",
                                 check_price(args.price, "add"), args.url)], []
    else:
        new, failures = fetch_all()
    for failure in failures:
        print(f"未更新 {failure}", file=sys.stderr)
    if not new:
        print("所有来源都没抓到，缓存保持不变", file=sys.stderr)
        return 1
    merged, added, revised = merge(cached, new)
    save_cache(args.cache, merged)
    print(f"已写入 {args.cache}：新增 {added}，修订 {revised}，共 {len(merged)} 条；失败 {len(failures)} 项")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

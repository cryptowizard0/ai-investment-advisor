#!/usr/bin/env python3
"""Replay the gold indicators week by week and show how the rulers spread the scores.

A check of the distribution, not a backtest: it says nothing about later gold prices.
Uses the same readers as gold.py on data up to each Friday, with two differences:
futures_excess is left out (expired single-month contracts are not reliably
available), and silver_lead uses the continuous contracts, including their roll jumps.
Prints a Markdown table; writes nothing.
"""
from __future__ import annotations

import argparse
import sys
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gold  # noqa: E402

START = date(2011, 7, 1)  # first week with a full five-year window of CFTC data (2006 on)
SKIPPED = "futures_excess"
WARMUP_YEARS = 11  # longest percentile window plus slack
CONTINUOUS = {"GC": "GC=F", "SI": "SI=F"}


class History(gold.Feeds):
    """Full series downloaded once; ``at`` gives the feeds as they stood on one day."""

    def __init__(self, start: date, end: date, now: datetime | None = None) -> None:
        super().__init__(end, now)
        self.first = date(start.year - WARMUP_YEARS, 1, 1)
        self.days = (end - self.first).days
        self.order: dict[int, list[date]] = {}  # sorted days of each series, kept across weeks

    def treasury(self, kind: str, column: str) -> gold.Points:
        def load() -> gold.Points:
            with ThreadPoolExecutor(4) as pool:
                years = pool.map(lambda y: gold.treasury_year(kind, column, y), range(max(self.first.year, 2003), self.today.year + 1))
                return {d: v for points in years for d, v in points.items()}
        return self._once((kind, column), load)

    def at(self, day: date) -> "Snapshot":
        return Snapshot(self, day)


class Snapshot:
    def __init__(self, history: History, day: date) -> None:
        self.history, self.today = history, day

    def _until(self, points: dict[date, Any]) -> dict[date, Any]:
        order = self.history.order
        if id(points) not in order:
            order[id(points)] = sorted(points)
        days = order[id(points)]
        return {d: points[d] for d in days[:bisect_right(days, self.today)] if d >= self.history.first}

    def treasury(self, kind: str, column: str) -> gold.Points:
        return self._until(self.history.treasury(kind, column))

    def cot(self, contract: str, years: int) -> dict[date, tuple[int, int, int]]:
        return self._until(self.history.cot(contract, years + self.history.days // 365))

    def closes(self, symbol: str, days: int) -> gold.Points:
        return self._until(self.history.closes(CONTINUOUS.get(symbol[:2], symbol), self.history.days))

    def index_closes(self, code: str) -> gold.Points:
        return self._until(self.history.index_closes(code))


def replay(history: History, indicators: list[gold.Row], start: date, end: date) -> list[dict[str, float]]:
    """One dict of readings per Friday; a week with any unavailable reading is an error, not a gap."""
    day = start + timedelta(days=(4 - start.weekday()) % 7)
    weeks = []
    while day <= end:
        feeds = history.at(day)
        weeks.append({r["id"]: gold.READERS[r["id"]](feeds, **r["params"])["value"] for r in indicators})
        day += timedelta(days=7)
    return weeks


def report(weeks: list[dict[str, float]], indicators: list[gold.Row]) -> str:
    def at(values: list[float], share: float) -> float:
        return sorted(values)[min(len(values) - 1, int(share * len(values)))]

    def part(hits: int) -> str:
        return f"{hits / len(weeks) * 100:.1f}%"

    out = ["| 指标 | 10% 位 | 中位 | 90% 位 | 0 分的周 | 100 分的周 |", "|---|---:|---:|---:|---:|---:|"]
    scores = {r["id"]: [gold.ac.risk_score(w[r["id"]], r["risk_low"], r["risk_high"]) for w in weeks] for r in indicators}
    for r in indicators:
        values = [w[r["id"]] for w in weeks]
        out.append(f"| {r['name']} | " + " | ".join(gold.ac.value_text(at(values, q), r) for q in (.1, .5, .9))
                   + f" | {part(scores[r['id']].count(0))} | {part(scores[r['id']].count(100))} |")
    totals = [gold.ac.weighted([{"score": scores[r["id"]][i], "weight": r["weight"]} for r in indicators]) for i in range(len(weeks))]
    zones = [gold.ac.zone(t, gold.ZONES) for t in totals]
    out += ["", f"{len(weeks)} 周，{len(indicators)} 项合成分：中位 {at(totals, .5):g}，90% 位 {at(totals, .9):g}，最高 {max(totals):g}",
            "，".join(f"{floor} 分起 {part(zones.count(code))}" for floor, code in reversed(gold.ZONES))]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=date.fromisoformat, default=START)
    parser.add_argument("--end", type=date.fromisoformat, default=datetime.now(gold.ac.TZ).date())
    parser.add_argument("--indicators", type=Path, default=gold.INDICATORS, help="try other rulers with an edited copy")
    args = parser.parse_args(argv)
    if not START <= args.start <= args.end:
        return gold.fail(f"--start 不能早于 {START}，也不能晚于 --end")
    try:
        indicators = [r for r in gold.load_indicators(args.indicators) if r["id"] != SKIPPED]
        weeks = replay(History(args.start, args.end), indicators, args.start, args.end)
    except Exception as exc:  # any source may fail; a partial distribution would mislead
        return gold.fail(f"无法检查标尺：{exc}")
    if not weeks:
        return gold.fail("这段时间里没有完整的一周")
    print(f"{args.start} 至 {args.end}，每周五一次\n\n{report(weeks, indicators)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

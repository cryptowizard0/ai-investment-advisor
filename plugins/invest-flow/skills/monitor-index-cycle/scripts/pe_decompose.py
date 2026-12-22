#!/usr/bin/env python3
"""Split each bull/bear cycle into valuation (P/E) and implied-earnings change.

Price = P/E x TTM earnings, so for any leg
    implied earnings change = (1 + price change) / (1 + P/E change) - 1.

P/E never confirms or voids a cycle. This helper only annotates the cycle
table and, for a pending bull, says which valuation cell the trough falls in
(see references/methodology.md section 4.2).

Percentiles use the shared definition in
market-data-router/scripts/index_valuation.py (strictly-below share, trailing
calendar-year window, >= 20 observations) so they match
monitor-index-valuation for the same series, date and window.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import json
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Sequence

SHARED_DIR = Path(__file__).resolve().parents[2] / "market-data-router" / "scripts"
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import index_valuation as iv  # noqa: E402

from calculate_cycles import (  # noqa: E402
    DEFAULT_GUARD_DAYS,
    Cycle,
    CycleResult,
    PricePoint,
    detect,
    load_prices,
    parse_date,
)

EARNINGS_BEAR_CUTOFF = -10.0  # implied TTM earnings fall beyond this -> 盈利杀
RESET_PERCENTILE = 60.0  # trough P/E percentile at or below this -> 估值已重置
DEFAULT_MAX_GAP_DAYS = 10
DEFAULT_PERCENTILE_YEARS = 10


@dataclass(frozen=True)
class PeSeries:
    dates: list[date]
    values: list[float]

    def at(self, day: date, max_gap_days: int) -> tuple[date, float] | None:
        """Latest observation on or before ``day`` within ``max_gap_days``."""
        index = bisect.bisect_right(self.dates, day) - 1
        if index < 0 or (day - self.dates[index]).days > max_gap_days:
            return None
        return self.dates[index], self.values[index]

    def percentile_ranked(self, value: float, day: date, years: int) -> iv.Ranked | None:
        """Shared-definition ranked percentile among observations in the
        ``years`` before ``day`` (``day`` itself excluded: only what was known
        before the turning point). ``years=0`` uses all prior observations."""
        return iv.windowed_percentile(value, iv.Series(self.dates, self.values),
                                      day, years, include_end=False)

    def percentile(self, value: float, day: date, years: int) -> tuple[float, date] | None:
        """Back-compatible (percentile, window_start) tuple."""
        ranked = self.percentile_ranked(value, day, years)
        if ranked is None:
            return None
        return ranked.percentile, ranked.window_start


@dataclass(frozen=True)
class Closes:
    dates: list[date]
    values: list[float]

    @classmethod
    def of(cls, prices: Sequence[PricePoint]) -> "Closes":
        ordered = sorted(prices, key=lambda point: point.date)
        return cls([p.date for p in ordered], [p.close for p in ordered])

    def at(self, day: date, max_gap_days: int) -> float | None:
        index = bisect.bisect_right(self.dates, day) - 1
        if index < 0 or (day - self.dates[index]).days > max_gap_days:
            return None
        return self.values[index]


def pe_at_turn(day: date, close: float, pe: PeSeries, closes: Closes,
               max_gap_days: int) -> tuple[float, float, bool] | None:
    """(P/E on ``day``, implied TTM earnings, estimated?) for a turning point.

    Uses the latest P/E observation on or before ``day``; when that is an
    earlier date, earnings are taken from the observation (close / P/E) and the
    P/E is rescaled to the turning-point close -- the methodology's ratio
    estimate, which assumes TTM earnings did not change in between.
    """
    observed = pe.at(day, max_gap_days)
    if observed is None:
        return None
    obs_date, obs_pe = observed
    obs_close = closes.at(obs_date, max_gap_days)
    if obs_close is None:
        return None
    earnings = obs_close / obs_pe
    if obs_date == day:
        return obs_pe, earnings, False
    return close / earnings, earnings, True


def load_pe(
    path: Path,
    date_column: str = "date",
    pe_column: str = "pe",
    as_of: date | None = None,
) -> PeSeries:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("P/E CSV has no header")
        names = {name.strip().casefold(): name for name in reader.fieldnames}
        try:
            date_key, pe_key = names[date_column.casefold()], names[pe_column.casefold()]
        except KeyError as exc:
            raise ValueError(f"missing column {exc}; available: {', '.join(reader.fieldnames)}") from exc
        rows = []
        for line_number, row in enumerate(reader, start=2):
            raw = (row[pe_key] or "").strip()
            if not raw:
                continue
            try:
                obs_date = parse_date(row[date_key])
                value = float(raw.replace(",", ""))
            except ValueError as exc:
                raise ValueError(f"invalid P/E row {line_number}: {raw!r}") from exc
            if value > 0 and (as_of is None or obs_date <= as_of):
                rows.append((obs_date, value))
    rows.sort(key=lambda item: item[0])
    if len(rows) < 2:
        raise ValueError("at least two positive P/E rows are required")
    for (prev_date, _), (curr_date, _) in zip(rows, rows[1:]):
        if prev_date == curr_date:
            raise ValueError(f"duplicate P/E date: {curr_date}")
    return PeSeries([d for d, _ in rows], [v for _, v in rows])


def implied_earnings_change(price_change_pct: float, pe_change_pct: float) -> float:
    return ((1 + price_change_pct / 100) / (1 + pe_change_pct / 100) - 1) * 100


def classify_bear(earnings_change_pct: float) -> str:
    return "盈利杀" if earnings_change_pct < EARNINGS_BEAR_CUTOFF else "估值杀"


def decompose_cycle(cycle: Cycle, pe: PeSeries, closes: Closes,
                    max_gap_days: int) -> dict[str, object]:
    start = pe_at_turn(cycle.start_date, cycle.start_close, pe, closes, max_gap_days)
    end = pe_at_turn(cycle.end_date, cycle.end_close, pe, closes, max_gap_days)
    row: dict[str, object] = {
        "kind": cycle.kind,
        "start_date": cycle.start_date.isoformat(),
        "end_date": cycle.end_date.isoformat(),
        "status": cycle.status,
        "return_pct": round(cycle.return_pct, 4),
        "start_pe": round(start[0], 2) if start else None,
        "start_pe_estimated": start[2] if start else None,
        "end_pe": round(end[0], 2) if end else None,
        "end_pe_estimated": end[2] if end else None,
        "pe_change_pct": None,
        "earnings_change_pct": None,
        "type": None,
    }
    if start and end:
        row["pe_change_pct"] = round((end[0] / start[0] - 1) * 100, 2)
        earnings = (end[1] / start[1] - 1) * 100
        row["earnings_change_pct"] = round(earnings, 2)
        if cycle.kind == "bear":
            row["type"] = classify_bear(earnings)
    return row


def valuation_cell(result: CycleResult, pe: PeSeries, prices: Sequence[PricePoint],
                   max_gap_days: int, percentile_years: int) -> dict[str, object] | None:
    """For a running bull: which cell its trough falls in.

    Historical failure rates of the 20% bull confirmation (S&P 500 since 1928
    plus SOX since 2012, see references/methodology.md section 6):
    估值已重置 ~18% voided (3/17); the other cells ~50% (10/20).
    """
    current = result.current
    if current is None or current.kind != "bull":
        return None
    bear = next((c for c in reversed(result.cycles)
                 if c.kind == "bear" and c.end_date == current.start.date), None)
    trough = pe_at_turn(current.start.date, current.start.close, pe, Closes.of(prices), max_gap_days)
    if bear is None or trough is None:
        return None
    closes = Closes.of(prices)
    bear_row = decompose_cycle(bear, pe, closes, max_gap_days)
    ranked = pe.percentile_ranked(trough[0], current.start.date, percentile_years)
    pct = ranked.percentile if ranked else None
    window_start = ranked.window_start if ranked else None
    window_label = iv.window_label(percentile_years, ranked)
    earnings = bear_row["earnings_change_pct"]
    if earnings is None or pct is None:
        cell = None
    elif earnings < EARNINGS_BEAR_CUTOFF:
        cell = "盈利杀"
    elif pct <= RESET_PERCENTILE:
        cell = "估值已重置"
    else:
        cell = "估值未重置"
    latest = pe.at(current.latest.date, max_gap_days)
    trend = smoothed_change(implied_earnings_series(prices, pe, max_gap_days))
    return {
        "stage": current.stage,
        "trough_date": current.start.date.isoformat(),
        "trough_pe": round(trough[0], 2),
        "trough_pe_percentile": round(pct, 1) if pct is not None else None,
        "percentile_years": percentile_years,
        "percentile_window_label": window_label,
        "percentile_window_start": window_start.isoformat() if window_start else None,
        "bear_pe_change_pct": bear_row["pe_change_pct"],
        "bear_earnings_change_pct": earnings,
        "latest_pe": latest[1] if latest else None,
        "latest_pe_date": latest[0].isoformat() if latest else None,
        "earnings_trend_13w_pct": trend,
        "cell": cell,
    }


def implied_earnings_series(prices: Sequence[PricePoint], pe: PeSeries,
                            max_gap_days: int) -> list[tuple[date, float]]:
    """Index close / P/E on each P/E observation date that has a close."""
    by_date = {p.date: p.close for p in prices}
    dates = sorted(by_date)
    if not dates:
        return []
    latest_price_date = dates[-1]
    out = []
    for day, value in zip(pe.dates, pe.values):
        if day > latest_price_date:
            continue
        index = bisect.bisect_right(dates, day) - 1
        if index < 0 or (day - dates[index]).days > max_gap_days:
            continue
        out.append((day, by_date[dates[index]] / value))
    return out


def smoothed_change(series: list[tuple[date, float]], weeks: int = 13,
                    window: int = 3) -> float | None:
    """Percentage change between the trailing ``window``-week average and the
    ``window``-week average ending ``weeks`` weeks earlier (calendar dates)."""
    if not series or weeks <= 0 or window <= 0:
        return None
    ordered = sorted(series, key=lambda item: item[0])
    end_date = ordered[-1][0]
    then_end = end_date - timedelta(weeks=weeks)
    if ordered[0][0] > then_end - timedelta(weeks=window - 1):
        return None
    now_start = end_date - timedelta(weeks=window)
    then_start = then_end - timedelta(weeks=window)
    now_values = [v for d, v in ordered if now_start < d <= end_date]
    then_values = [v for d, v in ordered if then_start < d <= then_end]
    min_points = 1 if window == 1 else 2
    if len(now_values) < min_points or len(then_values) < min_points:
        return None
    now = sum(now_values) / len(now_values)
    then = sum(then_values) / len(then_values)
    if then == 0:
        return None
    return round((now / then - 1) * 100, 2)


def render_markdown(rows: list[dict[str, object]], cell: dict[str, object] | None) -> str:
    def num(value: object, fmt: str) -> str:
        return "—" if value is None else format(value, fmt)

    def approx(row: dict[str, object], side: str) -> str:
        value = row[f"{side}_pe"]
        if value is None:
            return "—"
        return ("≈" if row[f"{side}_pe_estimated"] else "") + format(value, ".1f")

    labels = {"bull": "牛市", "bear": "熊市"}
    lines = [
        "| 周期 | 起始日 | 峰/谷日 | 幅度 | 起始 P/E | 结束 P/E | 估值变化 | 隐含盈利变化 | 类型 |",
        "|:--:|:--:|:--:|--:|--:|--:|--:|--:|:--:|",
    ]
    for idx, row in enumerate(rows):
        is_pending = (idx == len(rows) - 1 and cell is not None
                      and cell["stage"] == "pending" and row["kind"] == "bull")
        label = "反弹（待确认）" if is_pending else labels[row["kind"]]
        lines.append(
            f"| {label} | {row['start_date']} | {row['end_date']} | "
            f"{row['return_pct']:+.2f}% | {approx(row, 'start')} | {approx(row, 'end')} | "
            f"{num(row['pe_change_pct'], '+.1f')}{'%' if row['pe_change_pct'] is not None else ''} | "
            f"{num(row['earnings_change_pct'], '+.1f')}{'%' if row['earnings_change_pct'] is not None else ''} | "
            f"{row['type'] or '—'} |"
        )
    if any(row["start_pe_estimated"] or row["end_pe_estimated"] for row in rows):
        lines += ["", "`≈`：P/E 观测日早于拐点日，按“拐点收盘 ÷ 观测日隐含 TTM 盈利”估算，假设期间盈利不变。"]
    if cell:
        window_label = str(
            cell.get("percentile_window_label")
            or (f"{cell['percentile_years']} 年" if cell["percentile_years"] > 0 else "全样本")
        )
        heading = (
            "本轮反弹（牛市待确认）的估值格："
            if cell["stage"] == "pending" else "本轮牛市（已坐实）的估值格："
        )
        lines += [
            "",
            heading,
            f"- 低点 {cell['trough_date']} P/E {num(cell['trough_pe'], '.1f')}，"
            f"{window_label}分位 {num(cell['trough_pe_percentile'], '.1f')}%"
            f"（样本自 {cell['percentile_window_start'] or '—'}）",
            f"- 前一轮熊市：P/E {num(cell['bear_pe_change_pct'], '+.1f')}%，"
            f"隐含 TTM 盈利 {num(cell['bear_earnings_change_pct'], '+.1f')}%",
            f"- 最新 P/E {num(cell['latest_pe'], '.1f')}（{cell['latest_pe_date'] or '—'}）；"
            f"隐含 TTM 盈利近 13 周（3 周平滑）{num(cell['earnings_trend_13w_pct'], '+.1f')}%",
            f"- 所在格：**{cell['cell'] or '数据不足'}**"
            "（历史作废率：估值已重置约 18%，其他格约 50%；只作概率修正，不参与判定）",
        ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Annotate bull/bear cycles with P/E change and implied earnings change."
    )
    parser.add_argument("--prices-file", type=Path, required=True)
    parser.add_argument("--pe-file", type=Path, required=True,
                        help="CSV with date and index-level TTM P/E (one source, one caliber)")
    parser.add_argument("--pe-column", default="pe")
    parser.add_argument("--threshold", type=float, default=0.20)
    parser.add_argument("--seed-kind", choices=("auto", "bull", "bear"), default="auto")
    parser.add_argument("--guard-days", type=int, default=DEFAULT_GUARD_DAYS)
    parser.add_argument("--as-of", type=parse_date)
    parser.add_argument("--max-gap-days", type=int, default=DEFAULT_MAX_GAP_DAYS,
                        help="max days between a turning point and the P/E observation used")
    parser.add_argument("--percentile-years", type=int, default=DEFAULT_PERCENTILE_YEARS,
                        help="trailing years for P/E percentile window (default: 10; 0 = full history)")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    return parser


def run(argv: list[str] | None = None) -> str:
    args = build_parser().parse_args(argv)
    if args.percentile_years < 0:
        raise ValueError("percentile-years must be zero or positive")
    prices = load_prices(args.prices_file, as_of=args.as_of)
    pe = load_pe(args.pe_file, pe_column=args.pe_column, as_of=args.as_of)
    result = detect(prices, args.threshold, args.seed_kind, args.guard_days)
    closes = Closes.of(prices)
    rows = [decompose_cycle(c, pe, closes, args.max_gap_days) for c in result.cycles]
    cell = valuation_cell(result, pe, prices, args.max_gap_days, args.percentile_years)
    if args.format == "json":
        return json.dumps({"cycles": rows, "current": cell}, ensure_ascii=False, indent=2)
    return render_markdown(rows, cell)


def main() -> None:
    print(run())


if __name__ == "__main__":
    main()

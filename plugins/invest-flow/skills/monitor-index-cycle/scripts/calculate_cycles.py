#!/usr/bin/env python3
"""Detect index bull and bear cycles from daily closing prices."""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Sequence


DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y")
DEFAULT_GUARD_DAYS = 180
# Below this many finished cases the report says 样本不足 instead of showing counts.
MIN_RALLY_CASES = 10
STATE_LINE_NOTE = "作废线、转牛线、牛市确认线和熊市确认线（转熊裁决线）是固定规则算出的状态分界，不是买卖点。"
RALLY_OUTCOMES = {"upgraded": "升级为牛市", "voided": "作废", "reversed": "未确认升级即转入新熊市"}


@dataclass(frozen=True)
class PricePoint:
    date: date
    close: float


@dataclass(frozen=True)
class Cycle:
    kind: str
    start_date: date
    end_date: date
    start_close: float
    end_close: float
    duration_days: int
    return_pct: float
    status: str
    confirmed_date: date | None

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "start_date": self.start_date.isoformat(),
            "end_date": self.end_date.isoformat(),
            "start_close": round(self.start_close, 8),
            "end_close": round(self.end_close, 8),
            "duration_days": self.duration_days,
            "return_pct": round(self.return_pct, 8),
            "status": self.status,
            "confirmed_date": (
                self.confirmed_date.isoformat() if self.confirmed_date else None
            ),
        }


def parse_date(value: str) -> date:
    cleaned = value.strip()
    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(cleaned, date_format).date()
        except ValueError:
            continue
    raise ValueError(f"unsupported date: {value!r}")


def _resolve_column(fieldnames: Sequence[str], requested: str) -> str:
    normalized = {name.strip().casefold(): name for name in fieldnames}
    resolved = normalized.get(requested.strip().casefold())
    if resolved is None:
        raise ValueError(
            f"missing column {requested!r}; available columns: {', '.join(fieldnames)}"
        )
    return resolved


def load_prices(
    path: Path,
    date_column: str = "date",
    close_column: str = "close",
    as_of: date | None = None,
) -> list[PricePoint]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("price CSV has no header")
        date_key = _resolve_column(reader.fieldnames, date_column)
        close_key = _resolve_column(reader.fieldnames, close_column)
        points: list[PricePoint] = []
        for line_number, row in enumerate(reader, start=2):
            try:
                point_date = parse_date(row[date_key])
                close = float(row[close_key].strip().replace(",", "").replace("$", ""))
            except (AttributeError, TypeError, ValueError) as exc:
                raise ValueError(f"invalid price row {line_number}: {exc}") from exc
            if close <= 0:
                raise ValueError(f"invalid non-positive close on {point_date}: {close}")
            if as_of is None or point_date <= as_of:
                points.append(PricePoint(point_date, close))

    points.sort(key=lambda point: point.date)
    if len(points) < 2:
        raise ValueError("at least two price rows are required")
    for previous, current in zip(points, points[1:]):
        if previous.date == current.date:
            raise ValueError(f"duplicate price date: {current.date}")
    return points


def _make_cycle(
    kind: str,
    start: PricePoint,
    end: PricePoint,
    status: str,
    confirmed_date: date | None,
) -> Cycle:
    return Cycle(
        kind=kind,
        start_date=start.date,
        end_date=end.date,
        start_close=start.close,
        end_close=end.close,
        duration_days=(end.date - start.date).days,
        return_pct=(end.close / start.close - 1.0) * 100.0,
        status=status,
        confirmed_date=confirmed_date,
    )


@dataclass(frozen=True)
class VoidedRally:
    """A confirmed bull that failed: it undercut its starting trough without
    beating the prior bear's starting peak, within ``guard_days`` of rising."""

    start_date: date
    peak_date: date
    start_close: float
    peak_close: float
    confirmed_date: date | None
    void_date: date

    @property
    def return_pct(self) -> float:
        return (self.peak_close / self.start_close - 1.0) * 100.0

    def to_dict(self) -> dict[str, object]:
        return {
            "start_date": self.start_date.isoformat(),
            "peak_date": self.peak_date.isoformat(),
            "start_close": round(self.start_close, 8),
            "peak_close": round(self.peak_close, 8),
            "duration_days": (self.peak_date - self.start_date).days,
            "return_pct": round(self.return_pct, 8),
            "confirmed_date": (
                self.confirmed_date.isoformat() if self.confirmed_date else None
            ),
            "void_date": self.void_date.isoformat(),
        }


@dataclass(frozen=True)
class CurrentState:
    """Where the running cycle stands and which closes would change it."""

    kind: str
    stage: str  # "pending" (bull that may still be voided) or "confirmed"
    start: PricePoint
    extreme: PricePoint
    latest: PricePoint
    reverse_line: float  # close that confirms the opposite cycle (20% rule)
    void_line: float | None  # pending bull only: close below it voids the bull
    settle_line: float | None  # pending bull only: prior bear's starting peak
    settle_date: date | None  # pending bull only: start + guard days

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "stage": self.stage,
            "start_date": self.start.date.isoformat(),
            "start_close": round(self.start.close, 8),
            "extreme_date": self.extreme.date.isoformat(),
            "extreme_close": round(self.extreme.close, 8),
            "latest_date": self.latest.date.isoformat(),
            "latest_close": round(self.latest.close, 8),
            "reverse_line": round(self.reverse_line, 8),
            "void_line": round(self.void_line, 8) if self.void_line else None,
            "settle_line": round(self.settle_line, 8) if self.settle_line else None,
            "settle_date": self.settle_date.isoformat() if self.settle_date else None,
        }


@dataclass(frozen=True)
class CycleResult:
    cycles: list[Cycle]
    voided: list[VoidedRally]
    current: CurrentState | None
    threshold: float = 0.20
    guard_days: int = DEFAULT_GUARD_DAYS

    def to_dict(self) -> dict[str, object]:
        return {
            "params": {
                "threshold": self.threshold,
                "guard_days": self.guard_days,
            },
            "cycles": [cycle.to_dict() for cycle in self.cycles],
            "voided_rallies": [rally.to_dict() for rally in self.voided],
            "current": self.current.to_dict() if self.current else None,
        }


def rally_history(data: dict[str, Any]) -> dict[str, Any] | None:
    """How every earlier 20% rally off a bear low ended, from ``CycleResult.to_dict()``.

    One case per rally that triggered the observation period; a rally still pending is left
    out because it has no outcome yet. ``upgraded`` is the exact complement of the pending
    test in :func:`detect`: the rally's peak reached the prior bear's starting close, or came
    at least ``guard_days`` after the low. None when voiding is off, since nothing is pending then.
    """
    guard_days = int((data.get("params") or {}).get("guard_days", DEFAULT_GUARD_DAYS))
    current, cycles = data.get("current"), data.get("cycles")
    if not guard_days or not current or not cycles:
        return None
    cases = [
        {"start_date": r["start_date"], "trigger_date": r["confirmed_date"], "peak_date": r["peak_date"],
         "return_pct": r["return_pct"], "outcome": "voided", "void_date": r["void_date"]}
        for r in data.get("voided_rallies") or []
    ]
    for bear, bull in zip(cycles, cycles[1:]):
        if bull["kind"] != "bull" or (bull["status"] == "ongoing" and current["stage"] == "pending"):
            continue
        upgraded = bull["end_close"] >= bear["start_close"] or bull["duration_days"] >= guard_days
        cases.append({
            "start_date": bull["start_date"], "trigger_date": bear["confirmed_date"], "peak_date": bull["end_date"],
            "return_pct": bull["return_pct"], "outcome": "upgraded" if upgraded else "reversed", "void_date": None,
        })
    cases.sort(key=lambda case: case["start_date"])
    counts = {key: sum(case["outcome"] == key for case in cases) for key in RALLY_OUTCOMES}
    return {
        "sufficient": len(cases) >= MIN_RALLY_CASES,
        "min_cases": MIN_RALLY_CASES,
        "sample_start": cycles[0]["start_date"],
        "sample_end": current["latest_date"],
        "total": len(cases),
        **counts,
        "cases": cases,
    }


def rally_history_text(history: dict[str, Any] | None) -> str:
    """The one sentence reports may quote: raw counts, or 样本不足 without any."""
    if not history or not history["sufficient"]:
        return "历史同类情形：样本不足。"
    ends = f"其中 {history['upgraded']} 次后来升级为牛市，{history['voided']} 次作废"
    if history["reversed"]:
        ends += f"，{history['reversed']} 次未确认升级就转入新熊市"
    return f"历史同类情形共 {history['total']} 次，{ends}。"


def rally_history_notes(history: dict[str, Any] | None) -> list[str]:
    """Definition, sample range and limits that must accompany the counts."""
    if not history:
        return ["没有启用失败反弹作废规则，或缺少周期数据，无法统计。"]
    notes = [
        "同类情形：同一指数从熊市低点按收盘价涨满 20%、触发反弹观察的每一次，不含还没有结局的本轮。",
        f"样本范围：{history['sample_start']} 至 {history['sample_end']}。",
    ]
    if not history["sufficient"]:
        return [*notes, f"局限：有结局的情形少于 {history['min_cases']} 次，不列次数。"]
    return [*notes, "局限：只按“涨满 20%”归类，没有区分跌幅、速度和估值；同一轮熊市里的多次反弹分别计入，"
                    "彼此不独立；历史次数不代表本轮的结果。"]


def rally_history_table(history: dict[str, Any] | None) -> list[str]:
    """Markdown rows of every case, so the counts can be checked by hand."""
    if not history or not history["sufficient"]:
        return []
    return [
        "| 起涨日 | 涨满 20% 日 | 最高收盘日 | 最大涨幅 | 结局 | 作废日 |",
        "|:--:|:--:|:--:|--:|:--|:--:|",
        *(f"| {c['start_date']} | {c['trigger_date'] or '—'} | {c['peak_date']} | {c['return_pct']:+.2f}% | "
          f"{RALLY_OUTCOMES[c['outcome']]} | {c['void_date'] or '—'} |" for c in history["cases"]),
    ]


@dataclass
class _Leg:
    kind: str
    start: PricePoint
    end: PricePoint
    start_confirmed: date | None  # day this leg itself was confirmed
    end_confirmed: date  # day the opposite move confirmed this leg's end


def _rally_failed(bull_start: PricePoint, bull_peak: PricePoint,
                  bear_start: PricePoint, close: float, guard_days: int) -> bool:
    return (
        close < bull_start.close
        and bull_peak.close < bear_start.close
        and (bull_peak.date - bull_start.date).days < guard_days
    )


def detect(
    points: Iterable[PricePoint],
    threshold: float = 0.20,
    seed_kind: str = "auto",
    guard_days: int = DEFAULT_GUARD_DAYS,
) -> CycleResult:
    """Close-to-close threshold cycles with failed-rally voiding.

    A bull confirms on a 20% rise and a bear on a 20% fall, both backdated to
    the prior extreme. A confirmed bull is voided -- and the previous bear
    resumes from its original peak -- once a close undercuts the bull's
    starting trough, provided the bull never beat that bear's starting peak
    and rose for fewer than ``guard_days`` calendar days. This applies both
    while the bull is running and after a new bear has been confirmed from its
    peak. Bears are never voided. ``guard_days=0`` disables voiding.
    """
    ordered = sorted(points, key=lambda point: point.date)
    if len(ordered) < 2:
        raise ValueError("at least two price points are required")
    if not 0 < threshold < 1:
        raise ValueError("threshold must be between 0 and 1")
    if seed_kind not in {"auto", "bull", "bear"}:
        raise ValueError("seed_kind must be auto, bull, or bear")
    if guard_days < 0:
        raise ValueError("guard_days must be zero or positive")

    state: str | None = None if seed_kind == "auto" else seed_kind
    start = extreme = running_high = running_low = ordered[0]
    confirmed: date | None = None
    legs: list[_Leg] = []
    voided: list[VoidedRally] = []

    def void(bull_start: PricePoint, bull_peak: PricePoint,
             bull_confirmed: date | None, when: date) -> None:
        voided.append(VoidedRally(bull_start.date, bull_peak.date, bull_start.close,
                                  bull_peak.close, bull_confirmed, when))

    for point in ordered[1:]:
        if state is None:
            if point.close > running_high.close:
                running_high = point
            if point.close < running_low.close:
                running_low = point
            if point.close <= running_high.close * (1.0 - threshold):
                state, start, extreme, confirmed = "bear", running_high, point, point.date
            elif point.close >= running_low.close * (1.0 + threshold):
                state, start, extreme, confirmed = "bull", running_low, point, point.date
            continue

        if state == "bull":
            if point.close > extreme.close:
                extreme = point
            if (guard_days and legs and legs[-1].kind == "bear"
                    and _rally_failed(start, extreme, legs[-1].start, point.close, guard_days)):
                # Checked before the 20% rule so a close that both confirms a
                # new bear and undercuts the trough voids the rally at once.
                void(start, extreme, confirmed, point.date)
                bear = legs.pop()
                state, start, extreme, confirmed = "bear", bear.start, point, bear.start_confirmed
            elif point.close <= extreme.close * (1.0 - threshold):
                legs.append(_Leg("bull", start, extreme, confirmed, point.date))
                state, start, extreme, confirmed = "bear", extreme, point, point.date
        else:
            if point.close < extreme.close:
                extreme = point
            if point.close >= extreme.close * (1.0 + threshold):
                legs.append(_Leg("bear", start, extreme, confirmed, point.date))
                state, start, extreme, confirmed = "bull", extreme, point, point.date

        # Cascade failed-rally voiding whenever we are in a bear (whether we
        # stayed in one, just confirmed one, or just voided a nested rally).
        if state == "bear" and guard_days:
            while (len(legs) >= 2 and legs[-1].kind == "bull"
                   and legs[-2].kind == "bear"
                   and _rally_failed(legs[-1].start, legs[-1].end, legs[-2].start,
                                     point.close, guard_days)):
                bull = legs.pop()
                bear = legs.pop()
                void(bull.start, bull.end, bull.start_confirmed, point.date)
                start, extreme, confirmed = bear.start, point, bear.start_confirmed

    cycles = [
        _make_cycle(leg.kind, leg.start, leg.end, "completed", leg.end_confirmed)
        for leg in legs
    ]
    current: CurrentState | None = None
    if state is not None:
        cycles.append(_make_cycle(state, start, extreme, "ongoing", confirmed))
        latest = ordered[-1]
        if state == "bull":
            prior_bear = legs[-1] if legs and legs[-1].kind == "bear" else None
            settle_date = start.date + timedelta(days=guard_days)
            pending = bool(
                guard_days
                and prior_bear is not None
                and extreme.close < prior_bear.start.close
                and (extreme.date - start.date).days < guard_days
            )
            current = CurrentState(
                kind="bull",
                stage="pending" if pending else "confirmed",
                start=start,
                extreme=extreme,
                latest=latest,
                reverse_line=extreme.close * (1.0 - threshold),
                void_line=start.close if pending else None,
                settle_line=prior_bear.start.close if pending else None,
                settle_date=settle_date if pending else None,
            )
        else:
            current = CurrentState(
                kind="bear",
                stage="confirmed",
                start=start,
                extreme=extreme,
                latest=latest,
                reverse_line=extreme.close * (1.0 + threshold),
                void_line=None,
                settle_line=None,
                settle_date=None,
            )
    voided.sort(key=lambda rally: rally.start_date)
    return CycleResult(cycles, voided, current, threshold=threshold, guard_days=guard_days)


def detect_cycles(
    points: Iterable[PricePoint],
    threshold: float = 0.20,
    seed_kind: str = "auto",
    guard_days: int = DEFAULT_GUARD_DAYS,
) -> list[Cycle]:
    return detect(points, threshold, seed_kind, guard_days).cycles


def render_markdown(result: CycleResult) -> str:
    labels = {"bull": "牛市", "bear": "熊市"}
    statuses = {"completed": "已完成", "ongoing": "进行中"}
    lines = [
        "| 周期 | 起始日 | 峰/谷日 | 持续天数 | 幅度 | 状态 | 确认日 |",
        "|:--:|:--:|:--:|--:|--:|:--:|:--:|",
    ]
    for cycle in result.cycles:
        confirmed = cycle.confirmed_date.isoformat() if cycle.confirmed_date else "—"
        label = labels[cycle.kind]
        status = statuses[cycle.status]
        if (cycle.status == "ongoing" and result.current
                and result.current.stage == "pending"):
            label = "反弹"
            status = "进行中（牛市待确认）"
        lines.append(
            f"| {label} | {cycle.start_date.isoformat()} | "
            f"{cycle.end_date.isoformat()} | {cycle.duration_days} | "
            f"{cycle.return_pct:+.2f}% | {status} | {confirmed} |"
        )

    if result.voided:
        lines += [
            "",
            "作废的反弹（已并入前一轮熊市）：",
            "",
            "| 起涨日 | 见顶日 | 持续天数 | 涨幅 | 确认日 | 作废日 |",
            "|:--:|:--:|--:|--:|:--:|:--:|",
        ]
        for rally in result.voided:
            confirmed = rally.confirmed_date.isoformat() if rally.confirmed_date else "—"
            lines.append(
                f"| {rally.start_date.isoformat()} | {rally.peak_date.isoformat()} | "
                f"{(rally.peak_date - rally.start_date).days} | {rally.return_pct:+.2f}% | "
                f"{confirmed} | {rally.void_date.isoformat()} |"
            )

    current = result.current
    if current:
        latest = current.latest
        lines += ["", f"当前状态（截至 {latest.date.isoformat()}，最新收盘 {latest.close:,.2f}）："]
        if current.kind == "bull":
            if current.stage == "pending":
                lines += [
                    f"- 反弹（牛市待确认），{current.start.date.isoformat()} 起，本轮最高收盘 "
                    f"{current.extreme.close:,.2f}（{current.extreme.date.isoformat()}）",
                    f"- 作废线 {current.void_line:,.2f}：收盘跌破即反弹作废，前一轮熊市延续"
                    f"（距最新 {(current.void_line / latest.close - 1) * 100:+.2f}%）",
                    f"- 转牛线 {current.settle_line:,.2f}：收盘超过即确认升级为新牛市"
                    f"（距最新 {(current.settle_line / latest.close - 1) * 100:+.2f}%）",
                    f"- 转牛观察日 {current.settle_date.isoformat()}：此后再创本轮新高也确认升级为新牛市",
                ]
            else:
                lines.append(
                    f"- 牛市（已坐实），{current.start.date.isoformat()} 起，本轮最高收盘 "
                    f"{current.extreme.close:,.2f}（{current.extreme.date.isoformat()}）"
                )
            lines.append(
                f"- 熊市确认线 {current.reverse_line:,.2f}"
                f"（距最新 {(current.reverse_line / latest.close - 1) * 100:+.2f}%）"
            )
        else:
            lines += [
                f"- 熊市，{current.start.date.isoformat()} 起，本轮最低收盘 "
                f"{current.extreme.close:,.2f}（{current.extreme.date.isoformat()}）",
                f"- 牛市确认线 {current.reverse_line:,.2f}"
                f"（距最新 {(current.reverse_line / latest.close - 1) * 100:+.2f}%）",
            ]
        lines.append(f"- {STATE_LINE_NOTE}")
        if current.stage == "pending":
            history = rally_history(result.to_dict())
            lines += ["", rally_history_text(history), "", *(f"- {n}" for n in rally_history_notes(history))]
            if table := rally_history_table(history):
                lines += ["", *table]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Detect bull/bear cycles from a daily index close CSV."
    )
    parser.add_argument("--prices-file", type=Path, required=True)
    parser.add_argument("--date-column", default="date")
    parser.add_argument("--close-column", default="close")
    parser.add_argument("--threshold", type=float, default=0.20)
    parser.add_argument(
        "--seed-kind", choices=("auto", "bull", "bear"), default="auto"
    )
    parser.add_argument(
        "--guard-days",
        type=int,
        default=DEFAULT_GUARD_DAYS,
        help="void a failed rally that rose for fewer than this many days "
        "(0 disables voiding, i.e. the plain 20%% rule)",
    )
    parser.add_argument("--as-of", type=parse_date)
    parser.add_argument("--kind", choices=("all", "bull", "bear"), default="all")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    prices = load_prices(
        args.prices_file,
        date_column=args.date_column,
        close_column=args.close_column,
        as_of=args.as_of,
    )
    result = detect(
        prices,
        threshold=args.threshold,
        seed_kind=args.seed_kind,
        guard_days=args.guard_days,
    )
    if args.kind != "all":
        result = CycleResult(
            [cycle for cycle in result.cycles if cycle.kind == args.kind],
            result.voided,
            result.current,
            threshold=result.threshold,
            guard_days=result.guard_days,
        )
    if args.format == "markdown":
        print(render_markdown(result))
    else:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

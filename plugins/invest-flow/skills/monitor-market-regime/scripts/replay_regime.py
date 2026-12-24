#!/usr/bin/env python3
"""Weekly point-in-time historical replay for monitor-market-regime rules.

Reuses:
  - monitor-index-cycle/scripts/calculate_cycles.py  (detect, load_prices, PricePoint)
  - monitor-nhnl-bottom/scripts/build_nhnl.py        (compute_breadth, classify, presets)
  - monitor-market-regime/scripts/build_regime.py    (CONFLICT_MATRIX, evaluate_regime, resolve_index)

Supports both offline CSVs (``--index-file`` + ``--breadth-file`` or
``--prices-file``) and yfinance-backed live/cached mode (``--code SOX --code NDX``).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_regime as br  # noqa: E402

bn = br.bn
cc = br.cc

PROMPT_CATEGORIES = br.PROMPT_CATEGORIES
CATEGORY_DISPLAY = br.PROMPT_DISPLAY


# --------------------------------------------------------------------------
# Data loaders (offline & yfinance with optional cache)
# --------------------------------------------------------------------------


def _series_to_price_points(series: pd.Series) -> list[cc.PricePoint]:
    ordered = series.dropna().sort_index()
    return [cc.PricePoint(ts.date(), float(val)) for ts, val in ordered.items() if float(val) > 0]


def _load_index_series_csv(path: Path) -> pd.Series:
    frame = pd.read_csv(path, index_col=0, parse_dates=True)
    if frame.empty:
        raise ValueError(f"{path}: index CSV is empty")
    col = "close" if "close" in {c.casefold() for c in frame.columns} else frame.columns[0]
    for actual in frame.columns:
        if actual.casefold() == col:
            col = actual
            break
    series = frame[col].astype(float).dropna().sort_index()
    series = series[series > 0]
    if len(series) < 2:
        raise ValueError(f"{path}: need at least 2 positive index rows")
    return series


def _download_closes(tickers: list[str] | str, start: str, end: str | None) -> pd.DataFrame | pd.Series:
    import yfinance as yf

    kwargs: dict[str, Any] = {"start": start, "auto_adjust": True, "progress": False}
    if end:
        kwargs["end"] = end
    raw = yf.download(tickers, **kwargs)["Close"]
    if isinstance(tickers, str):
        if isinstance(raw, pd.DataFrame):
            return raw.iloc[:, 0].dropna()
        return raw.dropna()
    return raw


def _load_or_fetch_live(
    entry: dict[str, Any],
    *,
    start: date,
    as_of: date,
    cycle_start: date,
    cache_dir: Path | None,
) -> tuple[pd.Series, pd.DataFrame]:
    code = entry["code"]
    preset_name = entry.get("nhnl_preset")
    if not preset_name or preset_name not in bn.PRESETS:
        if preset_name in bn.PRESET_ERRORS:
            raise ValueError(bn.PRESET_ERRORS[preset_name])
        raise ValueError(f"{code} 没有内置 NH-NL 成分预设，请使用 --breadth-file 或 --prices-file 离线模式。")
    tickers = bn.PRESETS[preset_name]["tickers"]
    symbol = entry["yahoo_symbol"]
    breadth_start = start - timedelta(days=480)
    end_plus = (as_of + timedelta(days=1)).isoformat()

    index_cache = cache_dir / f"{code}-replay-index.csv" if cache_dir else None
    breadth_cache = cache_dir / f"{code}-replay-breadth.csv" if cache_dir else None

    if index_cache and index_cache.exists():
        index_series = _load_index_series_csv(index_cache)
    else:
        index_series = _download_closes(symbol, cycle_start.isoformat(), end_plus)
        if index_series.empty:
            raise ValueError(
                f"{code}：Yahoo 没有 {symbol} 的历史收盘，请使用 --index-file 加 "
                "--breadth-file 或 --prices-file 离线模式。"
            )
        if index_cache:
            index_cache.parent.mkdir(parents=True, exist_ok=True)
            index_series.rename("close").to_csv(index_cache, index_label="date")

    if breadth_cache and breadth_cache.exists():
        breadth = pd.read_csv(breadth_cache, index_col=0, parse_dates=True).sort_index()
    else:
        px = _download_closes(tickers, breadth_start.isoformat(), end_plus)
        if isinstance(px, pd.Series):
            px = px.to_frame(name=tickers[0])
        breadth = bn.compute_breadth(px, lookback=252)
        if breadth_cache:
            breadth_cache.parent.mkdir(parents=True, exist_ok=True)
            breadth.to_csv(breadth_cache, index_label="date")

    return index_series.loc[: as_of.isoformat()], breadth.loc[: as_of.isoformat()]


# --------------------------------------------------------------------------
# Replay engine
# --------------------------------------------------------------------------


def _extract_events(records: list[dict[str, Any]], key_fn) -> list[dict[str, Any]]:
    """Group contiguous weekly records with the same non-None key into events."""
    events: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for rec in records:
        key = key_fn(rec)
        if key is None:
            if cur is not None:
                events.append(cur)
                cur = None
            continue
        if cur is not None and cur["key"] == key:
            cur["end"] = rec["week"]
            cur["weeks"] += 1
            cur["records"].append(rec)
        else:
            if cur is not None:
                events.append(cur)
            cur = {"key": key, "start": rec["week"], "end": rec["week"], "weeks": 1, "records": [rec]}
    if cur is not None:
        events.append(cur)
    return events


def replay_index(
    code: str,
    index_series: pd.Series,
    breadth: pd.DataFrame,
    *,
    start: date,
    as_of: date,
    guard_days: int = cc.DEFAULT_GUARD_DAYS,
    threshold: float = 0.20,
) -> dict[str, Any]:
    """Run point-in-time weekly replay and summarize rules + 7 observations."""
    idx_s = index_series.dropna().sort_index().loc[: as_of.isoformat()]
    bd = breadth.sort_index().loc[: as_of.isoformat()]
    valid_bd = bd.dropna(subset=["weekly_ratio"])
    if valid_bd.empty:
        raise ValueError(f"{code}: 宽度序列没有有效的 weekly_ratio 数据")

    weekly_fridays = [
        ts.date()
        for ts in valid_bd["weekly_ratio"].resample("W-FRI").last().dropna().index
        if start <= ts.date() <= as_of
    ]
    if not weekly_fridays:
        raise ValueError(f"{code}: [{start}, {as_of}] 区间内无有效周线数据")

    all_points = _series_to_price_points(idx_s)
    full_result = cc.detect(all_points, threshold=threshold, seed_kind="auto", guard_days=guard_days)

    records: list[dict[str, Any]] = []
    prior_weeks: list[dict[str, Any]] = []
    current_leg_key: tuple[str, str] | None = None
    seen_non_p1 = False

    # Pre-split index points list by date for fast slicing via index pointer.
    point_dates = [p.date for p in all_points]
    pt_cursor = 0

    for fri in weekly_fridays:
        while pt_cursor < len(point_dates) and point_dates[pt_cursor] <= fri:
            pt_cursor += 1
        if pt_cursor < 2:
            continue
        sub_points = all_points[:pt_cursor]
        sub_res = cc.detect(sub_points, threshold=threshold, seed_kind="auto", guard_days=guard_days)
        if sub_res.current is None:
            continue
        cur_dict = sub_res.current.to_dict()
        cycle_state = br.cycle_state_from_current(cur_dict)
        leg_start = str(cur_dict.get("start_date") or "")
        anchor = br.cycle_anchor_date(cur_dict)

        fri_key = fri.isoformat()
        sub_bd = valid_bd.loc[:fri_key]
        sub_idx = idx_s.loc[:fri_key]
        cls = bn.classify(sub_bd, sub_idx if not sub_idx.empty else None)
        nhnl_state = cls["state"]
        p5_date = br._extract_p5_trigger_date(sub_bd, cls.get("reasons"))

        leg_key = (cycle_state, leg_start)
        if leg_key != current_leg_key:
            current_leg_key = leg_key
            seen_non_p1 = False

        p1_reappeared: bool | None = None
        if cycle_state == "pending":
            seen_non_p1, p1_reappeared = br.update_pending_p1_tracker(seen_non_p1, nhnl_state)

        raw_rule = br.CONFLICT_MATRIX[(cycle_state, nhnl_state)]
        # Match Issue #35 raw sample stats: unfiltered by 2-week confirm and P5 freshness,
        # while still distinguishing reappeared P1 from continuing P1.
        raw_prompt_code = raw_rule.prompt_code
        if raw_prompt_code == br.PROMPT_REAPPEARED_CAPITULATION and not p1_reappeared:
            raw_prompt_code = None
        regime = br.evaluate_regime(
            cycle_state,
            nhnl_state,
            cycle_leg_start=leg_start or None,
            anchor_date=anchor,
            p5_trigger_date=p5_date,
            p1_reappeared=p1_reappeared,
            prior_weeks=prior_weeks,
            week_in_progress=False,
            current_week_date=fri,
            conflict_evaluated=True,
        )

        rec = {
            "week": fri.isoformat(),
            "cycle_state": cycle_state,
            "leg_start": leg_start,
            "anchor_date": anchor.isoformat() if anchor else None,
            "nhnl_state": nhnl_state,
            "p5_trigger_date": p5_date.isoformat() if p5_date else None,
            "p1_reappeared": p1_reappeared,
            "raw_prompt_code": raw_prompt_code,
            "raw_prompt": raw_rule.prompt if raw_prompt_code else None,
            "filtered_raw_prompt_code": regime["raw_prompt_code"],
            "filtered_status": regime["status"],
            "filtered_prompt": regime["prompt"],
            "filtered_reason": regime["filtered_reason"],
        }
        records.append(rec)
        prior_weeks.append({
            "week_end": fri.isoformat(),
            "cycle_state": cycle_state,
            "cycle_leg_start": leg_start or None,
            "anchor_date": anchor,
            "nhnl_state": nhnl_state,
            "p5_trigger_date": p5_date,
            "p1_reappeared": p1_reappeared,
        })

    # Sample counts (raw vs filtered).
    raw_counts: dict[str, dict[str, int]] = {}
    filtered_counts: dict[str, dict[str, int]] = {}
    for cat in PROMPT_CATEGORIES:
        label = CATEGORY_DISPLAY[cat]
        raw_ev = _extract_events(records, lambda r, c=cat: c if (r["cycle_state"], r["raw_prompt_code"]) == c else None)
        flt_ev = _extract_events(
            records,
            lambda r, c=cat: c if (r["cycle_state"], r["filtered_raw_prompt_code"]) == c and r["filtered_status"] == "active" else None,
        )
        raw_counts[label] = {"weeks": sum(e["weeks"] for e in raw_ev), "events": len(raw_ev)}
        filtered_counts[label] = {"weeks": sum(e["weeks"] for e in flt_ev), "events": len(flt_ev)}

    # Observation 1: bull peaks & pre-bear-confirm PX/P0/P1 warnings (only while in bull state).
    bull_peaks = []
    for cyc in full_result.cycles:
        if cyc.kind != "bull" or cyc.status != "completed" or cyc.confirmed_date is None:
            continue
        if not (start <= cyc.end_date <= as_of):
            continue
        win_start = cyc.end_date - timedelta(weeks=13)
        hits = [
            r for r in records
            if win_start <= cc.parse_date(r["week"]) <= cyc.confirmed_date
            and r["cycle_state"] == "bull"
            and r["nhnl_state"] in ("PX", "P0", "P1")
        ]
        before = [r for r in hits if cc.parse_date(r["week"]) < cyc.end_date]
        bull_peaks.append({
            "peak_date": cyc.end_date.isoformat(),
            "confirmed_date": cyc.confirmed_date.isoformat(),
            "warned": bool(hits),
            "warned_before_peak": bool(before),
            "first_warning": hits[0]["week"] if hits else None,
        })

    # Observation 2: bear troughs & prior P1 lead times (exclude unsettled ongoing pending rally's bear).
    pending_start = (
        full_result.current.start.date
        if full_result.current is not None and full_result.current.stage == "pending"
        else None
    )
    bear_troughs = []
    for cyc in full_result.cycles:
        if cyc.kind != "bear" or cyc.status != "completed":
            continue
        if pending_start is not None and cyc.end_date == pending_start:
            continue
        if not (start <= cyc.end_date <= as_of):
            continue
        p1_hits = [
            r for r in records
            if cyc.start_date <= cc.parse_date(r["week"]) <= cyc.end_date
            and r["nhnl_state"] == "P1"
        ]
        lead_days = (cyc.end_date - cc.parse_date(p1_hits[0]["week"])).days if p1_hits else None
        bear_troughs.append({
            "trough_date": cyc.end_date.isoformat(),
            "had_p1": bool(p1_hits),
            "first_p1": p1_hits[0]["week"] if p1_hits else None,
            "lead_days": lead_days,
        })

    # Observation 3: 内部转弱 raw vs 2-week confirmed matched to bull peaks.
    def _matches_peak(event: dict[str, Any]) -> bool:
        ev_start = cc.parse_date(event["start"])
        ev_end = cc.parse_date(event["end"])
        for bp in bull_peaks:
            peak_d = cc.parse_date(bp["peak_date"])
            conf_d = cc.parse_date(bp["confirmed_date"])
            if ev_start <= conf_d and ev_end >= peak_d - timedelta(weeks=13):
                return True
        return False

    weak_cat = ("bull", br.PROMPT_INTERNAL_WEAKNESS)
    weak_raw_events = _extract_events(
        records, lambda r: "weak" if (r["cycle_state"], r["raw_prompt_code"]) == weak_cat else None
    )
    weak_conf_events = _extract_events(
        records,
        lambda r: "weak"
        if (r["cycle_state"], r["filtered_raw_prompt_code"]) == weak_cat and r["filtered_status"] == "active"
        else None,
    )
    weak_stats = {
        "raw_events": len(weak_raw_events),
        "raw_matched": sum(1 for e in weak_raw_events if _matches_peak(e)),
        "raw_false_alarms": sum(1 for e in weak_raw_events if not _matches_peak(e)),
        "confirmed_events": len(weak_conf_events),
        "confirmed_matched": sum(1 for e in weak_conf_events if _matches_peak(e)),
        "confirmed_false_alarms": sum(1 for e in weak_conf_events if not _matches_peak(e)),
    }

    # Observation 4: 熊市 × P5 residual vs fresh.
    bear_p5 = [
        {
            "week": r["week"],
            "anchor_date": r["anchor_date"],
            "p5_trigger_date": r["p5_trigger_date"],
            "residual": r["filtered_reason"] == "residual_p5",
        }
        for r in records
        if r["cycle_state"] == "bear" and r["nhnl_state"] == "P5"
    ]

    # Observations 5 & 6: pending legs outcomes vs P5 and reappeared P1.
    voided_starts = {v.start_date.isoformat() for v in full_result.voided}
    settled_starts = {
        c.start_date.isoformat()
        for c in full_result.cycles
        if c.kind == "bull"
        and not (
            c.status == "ongoing"
            and full_result.current is not None
            and full_result.current.stage == "pending"
        )
    }

    pending_legs: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        if r["cycle_state"] == "pending":
            pending_legs.setdefault(r["leg_start"], []).append(r)

    pending_p5_outcomes = {"settled": 0, "voided": 0, "ongoing": 0, "legs": []}
    pending_p1_reappear_outcomes = {"settled": 0, "voided": 0, "ongoing": 0, "legs": []}
    for leg_start, leg_recs in sorted(pending_legs.items()):
        outcome = (
            "voided" if leg_start in voided_starts
            else ("settled" if leg_start in settled_starts else "ongoing")
        )
        if any(r["nhnl_state"] == "P5" for r in leg_recs):
            pending_p5_outcomes[outcome] += 1
            pending_p5_outcomes["legs"].append({"start_date": leg_start, "outcome": outcome})
        if any(r["nhnl_state"] == "P1" and r["p1_reappeared"] for r in leg_recs):
            pending_p1_reappear_outcomes[outcome] += 1
            pending_p1_reappear_outcomes["legs"].append({"start_date": leg_start, "outcome": outcome})

    # Observation 7: P3 / P4 occurrences (unverified).
    p3_weeks = [r["week"] for r in records if r["nhnl_state"] == "P3"]
    p4_weeks = [r["week"] for r in records if r["nhnl_state"] == "P4"]

    return {
        "code": code,
        "start": start.isoformat(),
        "as_of": as_of.isoformat(),
        "weeks_replayed": len(records),
        "raw_counts": raw_counts,
        "filtered_counts": filtered_counts,
        "observations": {
            "bull_peaks": bull_peaks,
            "bear_troughs": bear_troughs,
            "internal_weakness": weak_stats,
            "bear_p5": bear_p5,
            "pending_p5": pending_p5_outcomes,
            "pending_p1_reappeared": pending_p1_reappear_outcomes,
            "p3_weeks": p3_weeks,
            "p4_weeks": p4_weeks,
            "p3_p4_status": "未验证",
        },
    }


def render_markdown(results: list[dict[str, Any]]) -> str:
    codes = " / ".join(r["code"] for r in results)
    lines = [
        f"# `monitor-market-regime` 历史回放汇总（{codes}）",
        "",
        "> 局限：使用现行成分股回溯，存在幸存者偏差；宽度取脚本状态，无人工复核；样本量少且指数间高度相关。以下仅说明规则由来，不构成统计验证。",
        "",
    ]

    for r in results:
        lines.append(f"- `{r['code']}`：{r['start']} 至 {r['as_of']}，共回放 **{r['weeks_replayed']}** 周。")
    lines += [
        "",
        "## 各类提示样本量（未经两周确认和 P5 过滤：周数 / 独立事件数）",
        "",
        "| cycle × 提示 | " + " | ".join(r["code"] for r in results) + " | 验证状态 |",
        "|---|" + "|".join("---:" for _ in results) + "|---|",
    ]
    for cat in PROMPT_CATEGORIES:
        label = CATEGORY_DISPLAY[cat]
        cells = [
            f"{r['raw_counts'][label]['weeks']} / {r['raw_counts'][label]['events']}"
            for r in results
        ]
        note = "含 P3/P4（**未验证**）" if cat == ("bear", br.PROMPT_POSSIBLE_TURN) else "—"
        lines.append(f"| {label} | " + " | ".join(cells) + f" | {note} |")

    lines += [
        "",
        "## 各类提示样本量（应用两周确认、P5 新确认与再现 P1 过滤后）",
        "",
        "| cycle × 提示 | " + " | ".join(r["code"] for r in results) + " |",
        "|---|" + "|".join("---:" for _ in results) + "|",
    ]
    for cat in PROMPT_CATEGORIES:
        label = CATEGORY_DISPLAY[cat]
        cells = [
            f"{r['filtered_counts'][label]['weeks']} / {r['filtered_counts'][label]['events']}"
            for r in results
        ]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")

    total_peaks = sum(len(r["observations"]["bull_peaks"]) for r in results)
    warned_peaks = sum(sum(1 for p in r["observations"]["bull_peaks"] if p["warned"]) for r in results)
    warned_before = sum(sum(1 for p in r["observations"]["bull_peaks"] if p["warned_before_peak"]) for r in results)
    total_troughs = sum(len(r["observations"]["bear_troughs"]) for r in results)
    trough_p1 = sum(sum(1 for t in r["observations"]["bear_troughs"] if t["had_p1"]) for r in results)
    weak_raw = sum(r["observations"]["internal_weakness"]["raw_events"] for r in results)
    weak_raw_hit = sum(r["observations"]["internal_weakness"]["raw_matched"] for r in results)
    weak_raw_fp = sum(r["observations"]["internal_weakness"]["raw_false_alarms"] for r in results)
    weak_c = sum(r["observations"]["internal_weakness"]["confirmed_events"] for r in results)
    weak_c_hit = sum(r["observations"]["internal_weakness"]["confirmed_matched"] for r in results)
    weak_c_fp = sum(r["observations"]["internal_weakness"]["confirmed_false_alarms"] for r in results)
    bear_p5_all = sum(len(r["observations"]["bear_p5"]) for r in results)
    bear_p5_res = sum(sum(1 for x in r["observations"]["bear_p5"] if x["residual"]) for r in results)
    pp5_s = sum(r["observations"]["pending_p5"]["settled"] for r in results)
    pp5_v = sum(r["observations"]["pending_p5"]["voided"] for r in results)
    pp1_s = sum(r["observations"]["pending_p1_reappeared"]["settled"] for r in results)
    pp1_v = sum(r["observations"]["pending_p1_reappeared"]["voided"] for r in results)
    p3_all = [w for r in results for w in r["observations"]["p3_weeks"]]
    p4_all = [w for r in results for w in r["observations"]["p4_weeks"]]

    lines += [
        "",
        "## 七项关键观察复现",
        "",
        "| 观察 | 汇总结果 |",
        "|---|---|",
        f"| 牛市顶 | 共 {total_peaks} 次；见顶前 13 周至熊市确认间出现 PX/P0/P1 共 {warned_peaks} 次（其中见顶前 {warned_before} 次） |",
        f"| 熊市底 | 共 {total_troughs} 次；见底前出现 P1 共 {trough_p1} 次 |",
        f"| 「内部转弱」 | 原始 {weak_raw} 次（对应顶部 {weak_raw_hit} / 误报 {weak_raw_fp}）；两周确认后 {weak_c} 次（对应顶部 {weak_c_hit} / 误报 {weak_c_fp}） |",
        f"| 熊市 × P5 | 共 {bear_p5_all} 周；其中残留剔除 {bear_p5_res} 周，本轮新确认 {bear_p5_all - bear_p5_res} 周 |",
        f"| 待确认期出现 P5 | 坐实 {pp5_s} 次 / 作废 {pp5_v} 次 |",
        f"| 待确认期再现 P1 | 坐实 {pp1_s} 次 / 作废 {pp1_v} 次 |",
        f"| P3 / P4（未验证） | P3 出现 {len(p3_all)} 周（{', '.join(p3_all) or '无'}）；P4 出现 {len(p4_all)} 周 |",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--code", action="append", required=True, help="index code(s), repeatable (e.g. SOX, NDX)")
    parser.add_argument("--start", type=cc.parse_date, default=date(2012, 1, 1))
    parser.add_argument("--as-of", type=cc.parse_date, default=date(2026, 12, 18))
    parser.add_argument("--cycle-start", type=cc.parse_date, default=date(2000, 1, 1))
    parser.add_argument("--cache-dir", type=Path, help="optional directory to cache downloaded replay CSVs")
    parser.add_argument("--index-file", type=Path, help="offline single-index CSV (date,close)")
    parser.add_argument("--breadth-file", type=Path, help="offline daily breadth CSV from compute_breadth()")
    parser.add_argument("--prices-file", type=Path, help="offline wide CSV of constituent closes (Date + tickers)")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    offline = bool(args.index_file or args.breadth_file or args.prices_file)
    if offline and len(args.code) != 1:
        print("error: offline mode accepts exactly one --code", file=sys.stderr)
        return 1

    registry = br.load_registry()
    results: list[dict[str, Any]] = []
    try:
        for raw_code in args.code:
            entry = br.resolve_index(raw_code, registry)
            code = entry["code"]
            if offline:
                if not args.index_file:
                    raise ValueError("offline mode requires --index-file")
                index_series = _load_index_series_csv(args.index_file)
                if args.breadth_file:
                    breadth = pd.read_csv(args.breadth_file, index_col=0, parse_dates=True).sort_index()
                elif args.prices_file:
                    px = pd.read_csv(args.prices_file, index_col=0, parse_dates=True).astype(float)
                    breadth = bn.compute_breadth(px, lookback=252)
                else:
                    raise ValueError("offline mode requires --breadth-file or --prices-file")
            else:
                index_series, breadth = _load_or_fetch_live(
                    entry,
                    start=args.start,
                    as_of=args.as_of,
                    cycle_start=args.cycle_start,
                    cache_dir=args.cache_dir,
                )
            results.append(
                replay_index(
                    code,
                    index_series,
                    breadth,
                    start=args.start,
                    as_of=args.as_of,
                )
            )
    except (br.ScopeError, FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

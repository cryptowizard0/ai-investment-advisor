#!/usr/bin/env python3
"""Render a self-contained, offline HTML dashboard for monitor-market-regime.

Reads local cache files and finished Markdown reports only (never fetches from
the network) and emits one self-contained HTML page per index report, plus a
snapshot JSON with the same stem holding the exact readings behind that page:
  - Header with scope badges (sector/industry scope note, small-sample note)
    and links back to the regime Markdown report + existing sub-reports
  - Top 3-dimension reading cards (cycle primary / NH-NL breadth / 10y valuation
    percentile) placed first right under the header
  - Status banner below the cards separating cycle-owned primary action from
    auxiliary breadth guidance (only strong breadth signals are highlighted;
    weak/status-note prompts stay low-contrast)
  - One-minute plain-language takeaways
  - Core full-width charts: price main chart (bull/bear shading + active cycle
    decision lines) and 10y TTM P/E valuation percentile chart
  - Key price ladder + settle date + next-review checklist
  - Auxiliary NH-NL breadth section: concise breadth data summary strip +
    weekly breadth ratio chart + NH-NL non-price triggers
  - Collapsible rule appendix at bottom (collapsed by default): 27-cell conflict
    matrix highlighting the active cell + current-cell interpretation
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
SKILLS_DIR = SCRIPT_DIR.parents[1]
CYCLE_SCRIPTS_DIR = SKILLS_DIR / "monitor-index-cycle" / "scripts"
NHNL_SCRIPTS_DIR = SKILLS_DIR / "monitor-nhnl-bottom" / "scripts"
VALUATION_SCRIPTS_DIR = SKILLS_DIR / "market-data-router" / "scripts"

for _path in (SCRIPT_DIR, CYCLE_SCRIPTS_DIR, NHNL_SCRIPTS_DIR, VALUATION_SCRIPTS_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import build_nhnl as bn  # noqa: E402
import build_regime as br  # noqa: E402
import calculate_cycles as cc  # noqa: E402
import index_valuation as iv  # noqa: E402
import render_nhnl_html as rnh  # noqa: E402

PRICE_WINDOW_DAYS = 365 * 5
BREADTH_CHART_WEEKS = 52
HISTORY_BREADTH_WEEKS = 156
HISTORY_YEARS = 10
CHART_W = 960
PLOT_LEFT = 62
PLOT_RIGHT_MARGIN = 172

REPORT_NAME_RE = re.compile(
    r"^monitor-market-regime-(?P<code>.+?)-(?P<date>\d{4}-\d{2}-\d{2})(?:\(\d+\))?\.md$"
)
STD_CODE_RE = re.compile(r"标准代码\s*`([^`]+)`")
DATE_FIELD_RE = {
    "analysis_date": re.compile(r"分析日期[：:]\s*(\d{4}-\d{2}-\d{2})"),
    "data_date": re.compile(r"行情数据截至[：:]\s*(\d{4}-\d{2}-\d{2})"),
}


# --------------------------------------------------------------------------
# Helpers & report parsing
# --------------------------------------------------------------------------

# Shared with the NH-NL dashboard so both pages stay visually consistent.
esc = rnh.esc
icon = rnh.icon
fmt_num = rnh.fmt_num
fmt_signed = rnh.fmt_signed


def inline_md(text: str) -> str:
    escaped = esc(text)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)


def fmt_pct(value: float, digits: int = 1) -> str:
    return f"{value:+.{digits}f}%".replace("-", "−")


def unique_pair(html_path: Path) -> tuple[Path, Path]:
    """Non-overwriting (HTML, snapshot JSON) paths that always share one stem."""
    n = 0
    while True:
        stem = f"{html_path.stem}({n})" if n else html_path.stem
        page, snapshot = html_path.with_name(f"{stem}{html_path.suffix}"), html_path.with_name(f"{stem}.json")
        if not page.exists() and not snapshot.exists():
            return page, snapshot
        n += 1


def rel_href(target: Path, out: Path) -> str:
    return quote(os.path.relpath(target.resolve(), out.resolve().parent).replace(os.sep, "/"))


def _extract_section_lines(text: str, heading: str) -> list[str]:
    """Return raw lines inside ``## <heading>`` up to the next level-2 heading."""
    pattern = re.compile(rf"^##\s+{re.escape(heading)}\s*$", re.M)
    match = pattern.search(text)
    if not match:
        return []
    rest = text[match.end() :]
    next_h = re.search(r"^##\s+", rest, re.M)
    body = rest[: next_h.start()] if next_h else rest
    return [ln.rstrip() for ln in body.splitlines() if ln.strip()]


def parse_regime_report(path: Path) -> dict[str, Any]:
    """Extract code, dates, replay inputs, AI conclusion, and one-minute takeaways from a finished regime report."""
    text = path.read_text(encoding="utf-8")
    code: str | None = None
    file_date: str | None = None
    name_match = REPORT_NAME_RE.match(path.name)
    if name_match:
        code = name_match.group("code")
        file_date = name_match.group("date")
    if not code:
        std_match = STD_CODE_RE.search(text)
        if std_match:
            code = std_match.group(1).strip()

    meta: dict[str, str | None] = {}
    for key, pattern in DATE_FIELD_RE.items():
        found = pattern.search(text)
        meta[key] = found.group(1) if found else None

    takeaways = [rnh.split_takeaway(item) for item in rnh.section_items(text, "白话速读")]
    conclusion = _extract_section_lines(text, "核心结论")

    return {
        "code": code,
        "analysis_date": meta["analysis_date"] or file_date,
        "data_date": meta["data_date"],
        "inputs": br.read_report_inputs(text),
        "conclusion": conclusion,
        "takeaways": takeaways,
        "text": text,
    }


def takeaways_from_snapshot(snap: dict[str, Any]) -> list[tuple[str, str]]:
    """Fallback one-minute takeaways derived from the same snapshot build_regime renders."""
    return [rnh.split_takeaway(item) for item in br.plain_summary_items(snap)]


def load_snapshot_json(path: Path) -> dict[str, Any]:
    """Load a ``build_regime.py --format json`` payload, rejecting anything else with a readable error."""
    if not path.is_file():
        raise FileNotFoundError(f"找不到快照 JSON：{path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"快照 JSON 无法解析：{path}（{exc}）") from exc
    required = ("analysis_date", "index", "cycle", "nhnl", "valuation", "regime", "ladder")
    missing = [key for key in required if not isinstance(payload, dict) or key not in payload]
    if missing or not isinstance(payload.get("index"), dict) or "code" not in payload["index"]:
        raise ValueError(
            f"{path} 不是 build_regime.py --format json 输出的周期判断快照"
            f"（缺少字段：{', '.join(missing) or 'index.code'}）。"
        )
    # Multi-index comparison rows stay in the Markdown report; the dashboard covers one index.
    # History is rebuilt from the caches on every render.
    return {k: v for k, v in payload.items() if k not in ("comparisons", "history")}


# --------------------------------------------------------------------------
# Sub-report link discovery (existing local files only, never future-dated)
# --------------------------------------------------------------------------


def _report_files(monitor_dir: Path, prefix: str, code: str, suffix: str) -> list[tuple[date, int, Path]]:
    """All ``{prefix}-{code}-{date}[(n)]{suffix}`` files as (date, revision, path)."""
    if not monitor_dir.is_dir():
        return []
    pattern = re.compile(
        rf"^{re.escape(prefix)}-{re.escape(code)}-(\d{{4}}-\d{{2}}-\d{{2}})(?:\((\d+)\))?{re.escape(suffix)}$"
    )
    found: list[tuple[date, int, Path]] = []
    for path in monitor_dir.iterdir():
        match = pattern.match(path.name)
        if match and path.is_file():
            found.append((cc.parse_date(match.group(1)), int(match.group(2) or 0), path))
    return found


def _find_latest_file(
    monitor_dir: Path,
    prefix: str,
    code: str,
    suffix: str,
    max_date: date | None = None,
    min_date: date | None = None,
) -> Path | None:
    """Newest (date, revision) report within [min_date, max_date]; never falls back to later files."""
    pool = [
        item
        for item in _report_files(monitor_dir, prefix, code, suffix)
        if (max_date is None or item[0] <= max_date) and (min_date is None or item[0] >= min_date)
    ]
    if not pool:
        return None
    pool.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return pool[0][2]


def _paired_html(md_path: Path, monitor_dir: Path, prefix: str, code: str) -> Path | None:
    """Newest same-date HTML revision whose page links back to ``md_path`` (render_*_html adds (n) suffixes)."""
    match = re.search(r"-(\d{4}-\d{2}-\d{2})(?:\(\d+\))?\.md$", md_path.name)
    if not match:
        return None
    md_day = cc.parse_date(match.group(1))
    candidates = sorted(
        (item for item in _report_files(monitor_dir, prefix, code, ".html") if item[0] == md_day),
        key=lambda item: item[1],
        reverse=True,
    )
    md_href = quote(md_path.name)
    for _, _, html_path in candidates:
        try:
            body = html_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if f'href="{md_href}"' in body or f'href="./{md_href}"' in body:
            return html_path
    # Pages that do not link back (older renders) still pair by exact stem.
    same_stem = md_path.with_suffix(".html")
    return same_stem if same_stem.is_file() else None


def _find_regime_report(monitor_dir: Path, snap: dict[str, Any]) -> Path | None:
    """Same-day regime Markdown (newest revision) whose data cutoff matches the snapshot."""
    day = cc.parse_date(snap["analysis_date"])
    pool = sorted(
        (item for item in _report_files(monitor_dir, "monitor-market-regime", snap["index"]["code"], ".md") if item[0] == day),
        key=lambda item: item[1],
        reverse=True,
    )
    for _, _, path in pool:
        try:
            data_date = parse_regime_report(path)["data_date"]
        except (OSError, UnicodeDecodeError):
            continue
        if data_date in (None, snap["cycle"]["data_date"]):
            return path
    return None


def discover_links(
    snap: dict[str, Any],
    *,
    monitor_dir: Path,
    regime_md: Path | None = None,
    cycle_html: Path | None = None,
    cycle_bull_report: Path | None = None,
    cycle_bear_report: Path | None = None,
    nhnl_report: Path | None = None,
    valuation_report: Path | None = None,
) -> dict[str, Path | None]:
    """Find existing local Markdown/HTML reports to link back to.

    Never emits dead links, never links a file dated after the analysis date, and never links a
    sub-report for a dimension the snapshot did not use (no data, or excluded by build_regime).
    """
    code = snap["index"]["code"]
    val_code = str(snap["index"].get("valuation_code") or code).upper()
    max_date = cc.parse_date(snap["analysis_date"])

    def _existing(p: Path | None) -> Path | None:
        return p if (p is not None and p.is_file()) else None

    md_path = _existing(regime_md) or _find_regime_report(monitor_dir, snap)

    # cycle: a pending rally only links the bull report build_regime accepted for this leg.
    cyc_bull = _existing(cycle_bull_report)
    if cyc_bull is None:
        if snap["cycle"]["state"] == "pending":
            cyc_bull = _existing(Path(snap["cycle"]["bull_report"])) if snap["cycle"].get("bull_report") else None
        else:
            cyc_bull = _find_latest_file(monitor_dir, "monitor-index-cycle-bull", code, ".md", max_date)
    cyc_bear = _existing(cycle_bear_report) or _find_latest_file(
        monitor_dir, "monitor-index-cycle-bear", code, ".md", max_date
    )
    cyc_html = _existing(cycle_html) or _find_latest_file(monitor_dir, "monitor-index-cycle", code, ".html", max_date)

    # NH-NL: only when the snapshot actually read breadth data.
    nhnl_md: Path | None = None
    nhnl_html: Path | None = None
    nhnl = snap["nhnl"]
    if nhnl["available"]:
        nhnl_md = _existing(nhnl_report)
        src = nhnl.get("source")
        if nhnl_md is None and src and str(src).endswith(".md"):
            nhnl_md = _existing(Path(src))
        if nhnl_md is None and nhnl.get("data_date"):
            # CSV-sourced reading: link a report covering the same week, not an older one.
            nhnl_week_start = br.monday_of_week(cc.parse_date(nhnl["data_date"]))
            nhnl_md = _find_latest_file(
                monitor_dir, "monitor-nhnl-bottom", code, ".md", max_date, min_date=nhnl_week_start
            )
        if nhnl_md is not None:
            nhnl_html = _paired_html(nhnl_md, nhnl_md.parent, "monitor-nhnl-bottom", code)

    # Valuation: only when the shared cache produced a reading.
    val_md: Path | None = None
    if snap["valuation"]["available"]:
        val_md = _existing(valuation_report) or _find_latest_file(
            monitor_dir, "monitor-index-valuation", code, ".md", max_date
        )
        if val_md is None and val_code != code:
            val_md = _find_latest_file(monitor_dir, "monitor-index-valuation", val_code, ".md", max_date)

    return {
        "regime_md": md_path,
        "cycle_html": cyc_html,
        "cycle_bull": cyc_bull,
        "cycle_bear": cyc_bear,
        "nhnl_md": nhnl_md,
        "nhnl_html": nhnl_html,
        "valuation_md": val_md,
    }


# --------------------------------------------------------------------------
# Local cache loaders for charts (strictly offline, cut at the snapshot's own dates)
# --------------------------------------------------------------------------


def _snapshot_source(snap_section: dict[str, Any], key: str, suffix: str) -> Path | None:
    raw = snap_section.get(key)
    if raw and str(raw).endswith(suffix):
        candidate = Path(str(raw))
        if candidate.is_file():
            return candidate
    return None


def _cycles_upto(cycles: list[dict[str, Any]], current: dict[str, Any]) -> list[dict[str, Any]]:
    """Clip a newer cycles.json history to the snapshot: completed legs before the current leg + the current leg."""
    cur_start = cc.parse_date(str(current["start_date"]))
    clipped: list[dict[str, Any]] = []
    for c in cycles:
        if cc.parse_date(str(c["start_date"])) >= cur_start:
            break
        leg = dict(c)
        if c.get("status") == "ongoing" or cc.parse_date(str(c["end_date"])) > cur_start:
            leg.update(status="completed", end_date=str(current["start_date"]), end_close=current["start_close"])
        clipped.append(leg)
    clipped.append({
        "kind": current["kind"],
        "status": "ongoing",
        "start_date": str(current["start_date"]),
        "end_date": str(current["latest_date"]),
        "start_close": current["start_close"],
        "end_close": current["latest_close"],
    })
    return clipped


def load_chart_series(
    snap: dict[str, Any],
    *,
    cache_root: Path,
    cycles_json: Path | None = None,
    close_file: Path | None = None,
    nhnl_csv: Path | None = None,
    valuation_file: Path | None = None,
) -> dict[str, Any]:
    """Load chart series from the same caches and cutoffs the snapshot used.

    Every cutoff comes from the snapshot (cycle data date, NH-NL data date, valuation
    observation date) and the valuation quartiles are the snapshot's own, so the charts can
    never show data the readings did not see.
    """
    code = snap["index"]["code"]
    val_code = str(snap["index"].get("valuation_code") or code).upper()
    cyc = snap["cycle"]
    cycle_date = cc.parse_date(cyc["data_date"])

    # 1. Price closes & cycle segments
    close_path = (
        close_file
        or _snapshot_source(cyc, "close_source", ".csv")
        or _snapshot_source(cyc, "source", ".csv")
        or (cache_root / "index-cycle" / f"{code}-close.csv")
    )
    prices: list[cc.PricePoint] = cc.load_prices(close_path, as_of=cycle_date) if close_path.is_file() else []

    json_path = (
        cycles_json
        or _snapshot_source(cyc, "source", ".json")
        or (cache_root / "index-cycle" / f"{code}-cycles.json")
    )
    cycles_list: list[dict[str, Any]] = []
    json_data = json.loads(json_path.read_text(encoding="utf-8")) if json_path.is_file() else None
    json_current = (json_data or {}).get("current")
    if json_data is not None and json_current and cc.parse_date(str(json_current["latest_date"])) == cycle_date:
        cycles_list = list(json_data.get("cycles") or [])
    elif prices:
        cycles_list = cc.detect(prices, guard_days=cc.DEFAULT_GUARD_DAYS).to_dict().get("cycles", [])
    elif json_data is not None:
        cycles_list = _cycles_upto(list(json_data.get("cycles") or []), cyc["current"])

    # 2. Weekly NH-NL breadth, cut at the breadth reading's own date
    nhnl = snap["nhnl"]
    breadth_weeks: pd.DataFrame | None = None
    breadth_history: pd.DataFrame | None = None
    if nhnl["available"] and nhnl.get("data_date"):
        nhnl_path = (
            nhnl_csv
            or _snapshot_source(nhnl, "source", ".csv")
            or (cache_root / "nhnl" / f"nhnl_daily_{code}.csv")
        )
        if nhnl_path.is_file():
            raw_df = pd.read_csv(nhnl_path, index_col=0, parse_dates=True).sort_index()
            raw_df = raw_df.loc[: nhnl["data_date"]]
            if {"nh", "nl", "weekly_ratio"}.issubset(raw_df.columns):
                wf = rnh.weekly_frame(raw_df)
                if not wf.empty:
                    breadth_weeks = wf.tail(BREADTH_CHART_WEEKS)
                    breadth_history = wf.tail(HISTORY_BREADTH_WEEKS)

    # 3. 10-year TTM P/E series ending on the snapshot's observation date
    val = snap["valuation"]
    val_points: list[tuple[date, float]] = []
    if val["available"] and val.get("data_date"):
        val_path = (
            valuation_file
            or _snapshot_source(val, "source", ".csv")
            or (cache_root / "index-valuation" / f"{val_code}-pe.csv")
        )
        if val_path.is_file():
            obs_date = cc.parse_date(val["data_date"])
            series = iv.load_series(val_path, as_of=obs_date)
            w_dates, w_vals = iv.window_values(series, obs_date, br.DEFAULT_VALUATION_YEARS, include_end=True)
            val_points = list(zip(w_dates, w_vals))

    return {
        "prices": prices,
        "cycles": cycles_list,
        "breadth_weeks": breadth_weeks,
        "breadth_history": breadth_history,
        "val_points": val_points,
        "val_quantiles": val.get("quantiles") if val_points else None,
    }


def history_payload(snap: dict[str, Any], series: dict[str, Any]) -> dict[str, Any] | None:
    """History behind the readings, for programs that redraw it (the site home page).

    Built from the chart series, so it shares every cutoff with the page and its snapshot.
    Medians cover every completed cycle in the data, the first included; the running one is what
    readers compare against them.
    """
    current = snap["cycle"].get("current")
    cycles = [
        {
            "kind": c["kind"],
            "status": c["status"],
            "start_date": str(c["start_date"]),
            "end_date": str(c["end_date"]),
            "start_close": round(float(c["start_close"]), 2),
            "end_close": round(float(c["end_close"]), 2),
            "return_pct": round((float(c["end_close"]) / float(c["start_close"]) - 1) * 100, 2),
        }
        for c in series["cycles"]
    ]
    if not cycles:
        return None
    if current:
        # Clipped cycles.json legs end at the latest close; the running cycle always ends at its extreme.
        start, extreme = float(current["start_close"]), float(current["extreme_close"])
        cycles[-1].update(
            end_date=str(current["extreme_date"]),
            end_close=round(extreme, 2),
            return_pct=round((extreme / start - 1) * 100, 2),
        )

    def median(kind: str) -> dict[str, Any]:
        moves = [abs(c["return_pct"]) for c in cycles if c["kind"] == kind and c["status"] == "completed"]
        return {"count": len(moves), "median_pct": round(statistics.median(moves), 2) if moves else None}

    end = cc.parse_date(snap["cycle"]["data_date"])
    start = end.replace(year=end.year - HISTORY_YEARS, day=min(end.day, 28))
    closes = _weekly_points([p for p in series["prices"] if p.date >= start and math.isfinite(p.close)])
    pe_by_week = {d.isocalendar()[:2]: (d, v) for d, v in series["val_points"]}  # some sources are daily
    breadth = series["breadth_history"]
    breadth_date = snap.get("nhnl", {}).get("data_date")  # weeks are labelled by Friday; the last may be unfinished
    return {
        "cycles": cycles,
        "bull": median("bull"),
        "bear": median("bear"),
        "closes": [[p.date.isoformat(), round(p.close, 2)] for p in closes],
        "pe": [[d.isoformat(), round(float(v), 2)] for d, v in pe_by_week.values()],
        "breadth": (
            [[min(str(day.date()), breadth_date), round(float(r), 4)] for day, r in breadth["ratio"].items()]
            if breadth is not None
            else []
        ),
    }


def dump_snapshot(payload: dict[str, Any], history: dict[str, Any] | None) -> str:
    """Indented readings with the bulky history kept on one line."""
    readings = json.dumps(payload, ensure_ascii=False, indent=2).removesuffix("\n}")
    line = json.dumps(history, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return f'{readings},\n  "history": {line}\n}}\n'


# --------------------------------------------------------------------------
# Anti-overlap SVG layout helpers
# --------------------------------------------------------------------------


def resolve_label_positions(
    items: list[dict[str, Any]],
    y_min: float,
    y_max: float,
    min_gap: float = 17.0,
) -> list[dict[str, Any]]:
    """Deterministically spread right-margin labels vertically so none overlap."""
    if not items:
        return []
    ordered = sorted(items, key=lambda item: (item["raw_y"], item.get("priority", 0)))
    ys = [min(max(item["raw_y"], y_min), y_max) for item in ordered]
    for i in range(1, len(ys)):
        if ys[i] - ys[i - 1] < min_gap:
            ys[i] = ys[i - 1] + min_gap
    if ys[-1] > y_max:
        ys[-1] = y_max
        for i in range(len(ys) - 2, -1, -1):
            if ys[i + 1] - ys[i] < min_gap:
                ys[i] = ys[i + 1] - min_gap
    if ys[0] < y_min:
        ys[0] = y_min
        for i in range(1, len(ys)):
            if ys[i] - ys[i - 1] < min_gap:
                ys[i] = ys[i - 1] + min_gap
    return [{**item, "placed_y": py} for item, py in zip(ordered, ys)]


def _render_right_labels(
    items: list[dict[str, Any]],
    plot_right: float,
    y_min: float,
    y_max: float,
    min_gap: float = 17.0,
) -> str:
    placed = resolve_label_positions(items, y_min, y_max, min_gap=min_gap)
    parts: list[str] = []
    for item in placed:
        ry = item["raw_y"]
        py = item["placed_y"]
        cls = item.get("cls", "")
        parts.append(
            f'<polyline class="leader {cls}" points="{plot_right:.1f},{ry:.1f} '
            f'{plot_right + 6:.1f},{ry:.1f} {plot_right + 11:.1f},{py:.1f} {plot_right + 15:.1f},{py:.1f}"/>'
            f'<text class="rlabel {cls}" x="{plot_right + 19:.1f}" y="{py + 3.5:.1f}" '
            f'text-anchor="start">{esc(item["text"])}</text>'
        )
    return "".join(parts)


def _weekly_points(points: list[cc.PricePoint]) -> list[cc.PricePoint]:
    by_week: dict[tuple[int, int], cc.PricePoint] = {}
    for pt in points:
        by_week[pt.date.isocalendar()[:2]] = pt
    return list(by_week.values())


def _time_ticks(
    start_day: date,
    end_day: date,
    x_fn,
    plot_left: float,
    plot_right: float,
    min_x_gap: float = 64.0,
) -> list[tuple[float, str]]:
    """Choose non-overlapping date ticks across [start_day, end_day]."""
    span_days = max((end_day - start_day).days, 1)
    candidates: list[tuple[date, str]] = []
    if span_days > 365 * 4:
        step_yr = 2 if span_days > 365 * 11 else 1
        for yr in range(start_day.year, end_day.year + 1):
            if yr % step_yr == 0:
                d = date(yr, 1, 1)
                if start_day <= d <= end_day:
                    candidates.append((d, str(yr)))
    elif span_days > 400:
        for yr in range(start_day.year, end_day.year + 1):
            for mo in (1, 7):
                d = date(yr, mo, 1)
                if start_day <= d <= end_day:
                    candidates.append((d, f"{yr}-{mo:02d}" if mo == 1 else f"{mo}月"))
    else:
        for yr in range(start_day.year, end_day.year + 1):
            for mo in (1, 4, 7, 10):
                d = date(yr, mo, 1)
                if start_day <= d <= end_day:
                    candidates.append((d, f"{yr}-{mo:02d}" if mo == 1 else f"{mo}月"))

    selected: list[tuple[float, str]] = []
    last_x = plot_left - min_x_gap
    for d, label in candidates:
        px = x_fn(d)
        if px < plot_left + 16 or px > plot_right - 16:
            continue
        if px - last_x < min_x_gap:
            continue
        selected.append((px, label))
        last_x = px
    return selected


def _log_ticks(lo: float, hi: float) -> list[float]:
    for steps in ((1, 2, 5), (1, 1.5, 2, 3, 5, 7)):
        ticks = [
            m * 10 ** e
            for e in range(math.floor(math.log10(lo)), math.ceil(math.log10(hi)) + 1)
            for m in steps
            if lo <= m * 10 ** e <= hi
        ]
        if len(ticks) >= 3:
            return ticks
    return [lo, hi]


def _tick_str(value: float) -> str:
    if abs(value) >= 100:
        return f"{value:,.0f}"
    if abs(value) >= 10:
        return f"{value:,.1f}".rstrip("0").rstrip(".")
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _empty_chart_card(title: str, reason: str) -> str:
    return (
        f'<figure class="chart chart-empty">'
        f'<figcaption>{esc(title)}</figcaption>'
        f'<div class="empty-box">{icon("dash", 20)}<span><strong>无数据</strong> · {esc(reason)}</span></div>'
        f'</figure>'
    )


# --------------------------------------------------------------------------
# Charts: 1) Price Main Chart, 2) Breadth Sub-Chart, 3) Valuation Sub-Chart
# --------------------------------------------------------------------------


def _active_cycle_lines(current: dict[str, Any]) -> list[dict[str, Any]]:
    kind = current.get("kind")
    stage = current.get("stage")
    lines: list[dict[str, Any]] = []
    if kind == "bull" and stage == "pending":
        if current.get("settle_line") is not None:
            lines.append({"label": "转牛线", "level": float(current["settle_line"]), "cls": "line-bull", "priority": 1})
        if current.get("void_line") is not None:
            lines.append({"label": "作废线", "level": float(current["void_line"]), "cls": "line-bear", "priority": 2})
        lines.append({"label": "熊市确认", "level": float(current["reverse_line"]), "cls": "line-muted", "priority": 3})
    elif kind == "bull":
        lines.append({"label": "熊市确认", "level": float(current["reverse_line"]), "cls": "line-bear", "priority": 1})
    else:
        lines.append({"label": "牛市确认", "level": float(current["reverse_line"]), "cls": "line-bull", "priority": 1})
    return lines


HOVER_MAX_SLICES = 120


def _hover_hits(
    points: list[tuple[date, float]],
    x_fn: Any,
    *,
    chart: str,
    left: float,
    plot_right: float,
    top: float,
    plot_bottom: float,
    tip_fn: Any,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Downsample to <= HOVER_MAX_SLICES points (always keeping the last) and emit midpoint hit-rects + tooltip rows."""
    stride = max(1, len(points) // HOVER_MAX_SLICES)
    sampled = points[::stride]
    if sampled[-1] != points[-1]:
        sampled.append(points[-1])
    xs = [x_fn(d) for d, _ in sampled]
    hits: list[str] = []
    tips: list[dict[str, Any]] = []
    for i, (d, v) in enumerate(sampled):
        x_l = left if i == 0 else (xs[i - 1] + xs[i]) / 2
        x_r = plot_right if i == len(sampled) - 1 else (xs[i] + xs[i + 1]) / 2
        hits.append(
            f'<rect class="hit" data-chart="{chart}" data-i="{i}" data-x="{xs[i]:.1f}" '
            f'x="{x_l:.1f}" y="{top}" width="{max(x_r - x_l, 1.0):.1f}" height="{plot_bottom - top}"/>'
        )
        tips.append(tip_fn(d, v))
    return hits, tips


def render_price_chart(
    snap: dict[str, Any],
    prices: list[cc.PricePoint],
    cycles_list: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """Price main chart: bull/bear background shading + colored weekly curve + cycle price lines."""
    current = snap["cycle"]["current"]
    latest_date = cc.parse_date(str(current["latest_date"]))
    latest_close = float(current["latest_close"])
    cur_start = cc.parse_date(str(current["start_date"]))
    pending = snap["cycle"]["state"] == "pending"

    weekly_pts = _weekly_points(prices) if prices else []
    if weekly_pts and prices[-1].date > weekly_pts[-1].date:
        weekly_pts.append(prices[-1])

    # Determine focused window: last 5 years, extended earlier if current leg started earlier
    window_start = min(latest_date - timedelta(days=PRICE_WINDOW_DAYS), cur_start - timedelta(days=90))
    if weekly_pts:
        vis_pts = [p for p in weekly_pts if p.date >= window_start]
        if len(vis_pts) < 2:
            vis_pts = list(weekly_pts)
        series_pts = [(p.date, p.close) for p in vis_pts]
        source_note = "周收盘（取每周最后一个交易日）"
    elif cycles_list:
        turning: list[tuple[date, float]] = []
        for c in cycles_list:
            if c.get("start_close") is not None:
                turning.append((cc.parse_date(str(c["start_date"])), float(c["start_close"])))
            if c.get("end_close") is not None:
                turning.append((cc.parse_date(str(c["end_date"])), float(c["end_close"])))
        turning.append((latest_date, latest_close))
        turning.sort(key=lambda item: item[0])
        vis_turning = [pt for pt in turning if pt[0] >= window_start]
        series_pts = vis_turning if len(vis_turning) >= 2 else turning
        source_note = "周期峰谷点位（缺少逐日收盘 CSV）"
    else:
        return _empty_chart_card("价格主图（牛熊着色 + 价位线）", "缺少收盘序列与周期分段数据"), []

    if not series_pts:
        return _empty_chart_card("价格主图（牛熊着色 + 价位线）", "价格序列为空"), []

    first_day = series_pts[0][0]
    last_day = max(series_pts[-1][0], latest_date)
    x0 = first_day.toordinal()
    x1 = max(last_day.toordinal(), x0 + 1)

    level_lines = _active_cycle_lines(current)
    all_vals = [v for _, v in series_pts] + [latest_close] + [ln["level"] for ln in level_lines]
    raw_lo, raw_hi = min(all_vals), max(all_vals)
    use_log = raw_lo > 0 and (raw_hi / raw_lo) >= 3.5

    w, h, left, right, top, bottom = CHART_W, 276, PLOT_LEFT, PLOT_RIGHT_MARGIN, 18, 28
    plot_right = w - right
    plot_bottom = h - bottom

    if use_log:
        lo, hi = raw_lo * 0.92, raw_hi * 1.08
        lg_lo, lg_hi = math.log10(lo), math.log10(hi)
        ticks_y = _log_ticks(lo, hi)

        def y_fn(v: float) -> float:
            return top + (lg_hi - math.log10(max(v, 1e-6))) / max(lg_hi - lg_lo, 1e-6) * (plot_bottom - top)
    else:
        pad = (raw_hi - raw_lo) * 0.08 if raw_hi > raw_lo else (abs(raw_lo) * 0.1 or 1.0)
        ticks_y = rnh.nice_ticks(raw_lo - pad, raw_hi + pad, count=4)
        lo, hi = ticks_y[0], ticks_y[-1]

        def y_fn(v: float) -> float:
            return top + (hi - v) / max(hi - lo, 1e-6) * (plot_bottom - top)

    def x_fn(d: date) -> float:
        return left + (d.toordinal() - x0) / max(x1 - x0, 1) * (plot_right - left)

    # Background bull/bear bands clipped to [first_day, last_day]
    bands_svg: list[str] = []
    seg_lookup: list[tuple[date, date, str]] = []
    if cycles_list:
        for i, c in enumerate(cycles_list):
            s_d = cc.parse_date(str(c["start_date"]))
            is_cur = c.get("status") == "ongoing"
            e_d = last_day if is_cur else cc.parse_date(str(c["end_date"]))
            if e_d < first_day or s_d > last_day:
                continue
            cs = max(s_d, first_day)
            ce = min(e_d, last_day)
            kind = str(c["kind"])
            seg_lookup.append((cs, ce, "pending" if (is_cur and pending and kind == "bull") else kind))
            bx0, bx1 = x_fn(cs), x_fn(ce)
            cls = kind + (" pending" if (is_cur and pending and kind == "bull") else "")
            bands_svg.append(
                f'<rect class="band {cls}" x="{bx0:.1f}" y="{top}" '
                f'width="{max(bx1 - bx0, 1.0):.1f}" height="{plot_bottom - top}"/>'
            )
    else:
        # Fallback single band from current cycle state
        cur_kind = "bull" if snap["cycle"]["state"] in ("bull", "pending") else "bear"
        cls = cur_kind + (" pending" if pending else "")
        bands_svg.append(
            f'<rect class="band {cls}" x="{left}" y="{top}" '
            f'width="{plot_right - left}" height="{plot_bottom - top}"/>'
        )
        seg_lookup.append((first_day, last_day, "pending" if pending else cur_kind))

    # Y grid
    grid_svg = "".join(
        f'<line class="grid" x1="{left}" x2="{plot_right}" y1="{y_fn(v):.1f}" y2="{y_fn(v):.1f}"/>'
        f'<text class="tick" x="{left - 8}" y="{y_fn(v) + 4:.1f}" text-anchor="end">{_tick_str(v)}</text>'
        for v in ticks_y
    )

    # X ticks
    x_ticks = _time_ticks(first_day, last_day, x_fn, left, plot_right)
    xtick_svg = "".join(
        f'<line class="grid faint" x1="{px:.1f}" x2="{px:.1f}" y1="{top}" y2="{plot_bottom}"/>'
        f'<text class="tick" x="{px:.1f}" y="{h - 8}" text-anchor="middle">{esc(lbl)}</text>'
        for px, lbl in x_ticks
    )

    # Price polyline colored by cycle phase
    def _phase_at(d: date) -> str:
        for cs, ce, ph in seg_lookup:
            if cs <= d <= ce:
                return ph
        return snap["cycle"]["state"]

    polylines: list[str] = []
    if len(series_pts) >= 2:
        cur_phase = _phase_at(series_pts[0][0])
        chunk = [series_pts[0]]
        for pt in series_pts[1:]:
            ph = _phase_at(pt[0])
            if ph != cur_phase:
                chunk.append(pt)
                pts_str = " ".join(f"{x_fn(d):.1f},{y_fn(v):.1f}" for d, v in chunk)
                polylines.append(f'<polyline class="pline {cur_phase}" points="{pts_str}"/>')
                cur_phase = ph
                chunk = [pt]
            else:
                chunk.append(pt)
        if len(chunk) >= 2:
            pts_str = " ".join(f"{x_fn(d):.1f},{y_fn(v):.1f}" for d, v in chunk)
            polylines.append(f'<polyline class="pline {cur_phase}" points="{pts_str}"/>')
    else:
        d0, v0 = series_pts[0]
        polylines.append(f'<circle class="latest-dot" cx="{x_fn(d0):.1f}" cy="{y_fn(v0):.1f}" r="4"/>')

    # Horizontal decision lines + right-margin de-conflicted labels
    hlines_svg: list[str] = []
    label_items: list[dict[str, Any]] = []
    for ln in level_lines:
        ly = y_fn(ln["level"])
        hlines_svg.append(
            f'<line class="level-line {ln["cls"]}" x1="{left}" x2="{plot_right}" '
            f'y1="{ly:.1f}" y2="{ly:.1f}"/>'
        )
        label_items.append({
            "raw_y": ly,
            "text": f'{ln["label"]} {_tick_str(ln["level"])}',
            "cls": ln["cls"],
            "priority": ln["priority"],
        })

    lx, ly_latest = x_fn(latest_date), y_fn(latest_close)
    latest_svg = f'<circle class="latest-dot" cx="{lx:.1f}" cy="{ly_latest:.1f}" r="4.5"/>'
    label_items.append({
        "raw_y": ly_latest,
        "text": f"最新 {_tick_str(latest_close)}",
        "cls": "line-latest",
        "priority": 0,
    })
    right_labels_svg = _render_right_labels(label_items, plot_right, top + 8, plot_bottom - 6, min_gap=18.0)

    # Interactive hover hits (downsampled for a lightweight DOM)
    phase_names = {"bull": "牛市", "pending": "反弹（牛市待确认）", "bear": "熊市"}
    hits_svg, tip_data = _hover_hits(
        series_pts, x_fn, chart="price", left=left, plot_right=plot_right, top=top, plot_bottom=plot_bottom,
        tip_fn=lambda d, v: {"d": d.isoformat(), "v": round(v, 2), "p": phase_names.get(_phase_at(d), "")},
    )

    scale_tag = " · 对数坐标" if use_log else ""
    legend = (
        '<div class="legend">'
        '<span><i class="sw bull"></i>牛市</span>'
        '<span><i class="sw bear"></i>熊市</span>'
        + ('<span><i class="sw pending"></i>反弹（牛市待确认）</span>' if pending else "")
        + '<span><i class="sw dash-line"></i>关键裁决价位线</span>'
        + "</div>"
    )
    svg = (
        f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="指数价格主图：牛熊区间着色与关键裁决价位线">'
        f'{"".join(bands_svg)}{grid_svg}{xtick_svg}{"".join(hlines_svg)}'
        f'{"".join(polylines)}{latest_svg}{right_labels_svg}'
        f'<line class="cursor" data-chart="price" x1="0" x2="0" y1="{top}" y2="{plot_bottom}"/>'
        f'{"".join(hits_svg)}</svg>'
    )
    figure = (
        f'<figure class="chart"><figcaption>价格主图（牛熊着色 + 价位线）· {esc(source_note)}{scale_tag}</figcaption>'
        f'{legend}{svg}</figure>'
    )
    return figure, tip_data


def render_breadth_chart(
    snap: dict[str, Any],
    breadth_weeks: pd.DataFrame | None,
) -> tuple[str, list[dict[str, Any]]]:
    """NH-NL weekly breadth ratio bar chart with capitulation and confirmation lines."""
    if breadth_weeks is None or breadth_weeks.empty:
        nhnl = snap["nhnl"]
        if not nhnl["available"]:
            reason = "缺少宽度数据（无 nhnl_daily 缓存与 nhnl 报告），不判冲突"
        elif nhnl["conflict_evaluated"]:
            reason = (
                f"缺少 nhnl_daily 缓存，无法绘制周比率；宽度读数取自 nhnl 报告"
                f"（{nhnl['reviewed_state']}，数据截至 {nhnl['data_date']}），已参与冲突判定"
            )
        else:
            reason = "缺少 nhnl_daily 缓存，无法绘制周比率；宽度读数跨周过期，不判冲突"
        return _empty_chart_card("宽度副图（NH-NL 周宽度比率）", reason), []

    ratios = breadth_weeks["ratio"]
    n_weeks = len(breadth_weeks)
    w, h, left, right, top, bottom = CHART_W, 176, PLOT_LEFT, PLOT_RIGHT_MARGIN, 14, 24
    plot_right = w - right
    plot_bottom = h - bottom
    plot_w = plot_right - left
    step = plot_w / max(n_weeks, 1)
    xs = [left + step * (i + 0.5) for i in range(n_weeks)]

    lo = min(float(ratios.min()), bn.RATIO_CAPITULATION) - 0.14
    hi = max(float(ratios.max()), bn.RATIO_BULL_CONFIRM) + 0.14

    def y_fn(v: float) -> float:
        return top + (hi - v) / max(hi - lo, 1e-6) * (plot_bottom - top)

    zero_y = y_fn(0.0)
    grid_svg = "".join(
        f'<line class="grid" x1="{left}" x2="{plot_right}" y1="{y_fn(v):.1f}" y2="{y_fn(v):.1f}"/>'
        f'<text class="tick" x="{left - 8}" y="{y_fn(v) + 4:.1f}" text-anchor="end">{v:g}</text>'
        for v in rnh.nice_ticks(lo, hi, count=4)
        if lo <= v <= hi and abs(v) > 1e-9
    )

    bar_w = max(min(step * 0.64, 16.0), 1.8)
    bars_svg: list[str] = []
    for x_pos, v in zip(xs, ratios):
        cls = "bar-pos" if v >= 0 else "bar-neg"
        y0, y1 = sorted((zero_y, y_fn(float(v))))
        bars_svg.append(
            f'<rect class="{cls}" x="{x_pos - bar_w / 2:.1f}" y="{y0:.1f}" '
            f'width="{bar_w:.1f}" height="{max(y1 - y0, 1.0):.1f}" rx="1.5"/>'
        )

    # Threshold lines + right-margin non-overlapping labels
    thresh_svg: list[str] = []
    label_items: list[dict[str, Any]] = []
    for val, lbl, cls, prio in (
        (bn.RATIO_BULL_CONFIRM, f"宽度确认 {fmt_signed(bn.RATIO_BULL_CONFIRM)}", "line-bull", 1),
        (0.0, "零轴 0", "line-muted", 2),
        (bn.RATIO_CAPITULATION, f"投降线 {fmt_signed(bn.RATIO_CAPITULATION)}", "line-bear", 3),
    ):
        ty = y_fn(val)
        if abs(val) > 1e-9:
            thresh_svg.append(
                f'<line class="level-line {cls}" x1="{left}" x2="{plot_right}" y1="{ty:.1f}" y2="{ty:.1f}"/>'
            )
        label_items.append({"raw_y": ty, "text": lbl, "cls": cls, "priority": prio})

    latest_ratio = float(ratios.iloc[-1])
    label_items.append({
        "raw_y": y_fn(latest_ratio),
        "text": f"最新 {fmt_signed(latest_ratio)}",
        "cls": "line-latest",
        "priority": 0,
    })
    right_labels = _render_right_labels(label_items, plot_right, top + 8, plot_bottom - 6, min_gap=17.0)

    # X ticks (respecting min spacing)
    xtick_svg: list[str] = []
    last_tx = left - 64.0
    last_ym = None
    for i, dt in enumerate(breadth_weeks.index):
        ym = (dt.year, dt.month)
        if ym != last_ym and dt.month in (1, 4, 7, 10):
            if xs[i] - last_tx >= 64.0 and left + 12 <= xs[i] <= plot_right - 12:
                lbl = f"{dt.year}-{dt.month:02d}" if dt.month == 1 or not xtick_svg else f"{dt.month}月"
                xtick_svg.append(f'<text class="tick" x="{xs[i]:.1f}" y="{h - 7}" text-anchor="middle">{lbl}</text>')
                last_tx = xs[i]
        last_ym = ym

    hits_svg: list[str] = []
    tip_data: list[dict[str, Any]] = []
    for i, (dt, row) in enumerate(breadth_weeks.iterrows()):
        hits_svg.append(
            f'<rect class="hit" data-chart="breadth" data-i="{i}" data-x="{xs[i]:.1f}" '
            f'x="{xs[i] - step / 2:.1f}" y="{top}" width="{step:.1f}" height="{plot_bottom - top}"/>'
        )
        tip_data.append({
            "w": str(dt.date()),
            "nh": int(row["nh"]),
            "nl": int(row["nl"]),
            "r": round(float(row["ratio"]), 3),
        })

    stale_tag = " · 跨周过期（不判冲突）" if not snap["nhnl"]["conflict_evaluated"] else ""
    n_uni = snap["nhnl"].get("n_universe") or snap["index"]["nominal_constituents"]
    svg = (
        f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="NH-NL 周宽度比率柱状图，含投降线与宽度确认线">'
        f'{grid_svg}<line class="axis" x1="{left}" x2="{plot_right}" y1="{zero_y:.1f}" y2="{zero_y:.1f}"/>'
        f'<text class="tick" x="{left - 8}" y="{zero_y + 4:.1f}" text-anchor="end">0</text>'
        f'{"".join(thresh_svg)}{"".join(bars_svg)}{"".join(xtick_svg)}{right_labels}'
        f'<line class="cursor" data-chart="breadth" x1="0" x2="0" y1="{top}" y2="{plot_bottom}"/>'
        f'{"".join(hits_svg)}</svg>'
    )
    figure = (
        f'<figure class="chart"><figcaption>宽度副图 · 近 {n_weeks} 周 NH-NL 比率'
        f'（样本 {n_uni} 只{stale_tag}）</figcaption>{svg}</figure>'
    )
    return figure, tip_data


def render_valuation_chart(
    snap: dict[str, Any],
    val_points: list[tuple[date, float]],
    val_quantiles: dict[str, float] | None,
) -> tuple[str, list[dict[str, Any]]]:
    """10-year TTM P/E line with 25%/50%/75% quantile band (display only)."""
    if not val_points:
        return (
            _empty_chart_card(
                "估值副图（TTM P/E · 仅展示）",
                "缺少共用估值缓存，不影响结论或动作",
            ),
            [],
        )

    w, h, left, right, top, bottom = CHART_W, 200, PLOT_LEFT, PLOT_RIGHT_MARGIN, 16, 26
    plot_right = w - right
    plot_bottom = h - bottom

    first_day, last_day = val_points[0][0], val_points[-1][0]
    x0 = first_day.toordinal()
    x1 = max(last_day.toordinal(), x0 + 1)

    vals = [v for _, v in val_points]
    if val_quantiles:
        vals.extend(val_quantiles.values())
    raw_lo, raw_hi = min(vals), max(vals)
    pad = (raw_hi - raw_lo) * 0.08 if raw_hi > raw_lo else (abs(raw_lo) * 0.1 or 1.0)
    ticks_y = rnh.nice_ticks(max(0.0, raw_lo - pad), raw_hi + pad, count=4)
    lo, hi = ticks_y[0], ticks_y[-1]

    def x_fn(d: date) -> float:
        return left + (d.toordinal() - x0) / max(x1 - x0, 1) * (plot_right - left)

    def y_fn(v: float) -> float:
        return top + (hi - v) / max(hi - lo, 1e-6) * (plot_bottom - top)

    grid_svg = "".join(
        f'<line class="grid" x1="{left}" x2="{plot_right}" y1="{y_fn(v):.1f}" y2="{y_fn(v):.1f}"/>'
        f'<text class="tick" x="{left - 8}" y="{y_fn(v) + 4:.1f}" text-anchor="end">{_tick_str(v)}x</text>'
        for v in ticks_y
    )
    xtick_svg = "".join(
        f'<line class="grid faint" x1="{px:.1f}" x2="{px:.1f}" y1="{top}" y2="{plot_bottom}"/>'
        f'<text class="tick" x="{px:.1f}" y="{h - 7}" text-anchor="middle">{esc(lbl)}</text>'
        for px, lbl in _time_ticks(first_day, last_day, x_fn, left, plot_right)
    )

    band_svg = ""
    q_lines: list[str] = []
    label_items: list[dict[str, Any]] = []
    if val_quantiles:
        y75 = y_fn(val_quantiles["p75"])
        y50 = y_fn(val_quantiles["p50"])
        y25 = y_fn(val_quantiles["p25"])
        band_svg = (
            f'<rect class="iqr-band" x="{left}" y="{min(y75, y25):.1f}" '
            f'width="{plot_right - left}" height="{max(abs(y25 - y75), 1.0):.1f}"/>'
        )
        for q_val, q_lbl, cls, prio in (
            (val_quantiles["p75"], f"75%分位 {val_quantiles['p75']:.1f}x", "line-muted", 1),
            (val_quantiles["p50"], f"50%中位 {val_quantiles['p50']:.1f}x", "line-val", 2),
            (val_quantiles["p25"], f"25%分位 {val_quantiles['p25']:.1f}x", "line-muted", 3),
        ):
            qy = y_fn(q_val)
            q_lines.append(
                f'<line class="level-line {cls}" x1="{left}" x2="{plot_right}" y1="{qy:.1f}" y2="{qy:.1f}"/>'
            )
            label_items.append({"raw_y": qy, "text": q_lbl, "cls": cls, "priority": prio})

    pts_str = " ".join(f"{x_fn(d):.1f},{y_fn(v):.1f}" for d, v in val_points)
    line_svg = (
        f'<polyline class="val-line" points="{pts_str}"/>'
        if len(val_points) >= 2
        else f'<circle class="latest-dot" cx="{x_fn(val_points[0][0]):.1f}" cy="{y_fn(val_points[0][1]):.1f}" r="4"/>'
    )
    ld, lv = val_points[-1]
    latest_dot = f'<circle class="latest-dot" cx="{x_fn(ld):.1f}" cy="{y_fn(lv):.1f}" r="4.5"/>'
    label_items.append({
        "raw_y": y_fn(lv),
        "text": f"最新 {lv:.1f}x",
        "cls": "line-latest",
        "priority": 0,
    })
    right_labels = _render_right_labels(label_items, plot_right, top + 8, plot_bottom - 6, min_gap=17.0)

    hits_svg, tip_data = _hover_hits(
        val_points, x_fn, chart="val", left=left, plot_right=plot_right, top=top, plot_bottom=plot_bottom,
        tip_fn=lambda d, v: {"d": d.isoformat(), "pe": round(v, 2)},
    )

    val = snap["valuation"]
    pct_str = f"当前 {val['percentile']:.1f}% 分位" if val.get("percentile") is not None else "样本不足"
    stale_tag = " · 过期仍展示" if val.get("freshness") == "过期" else ""
    svg = (
        f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="近 10 年 TTM P/E 走势与四分位带（仅展示）">'
        f'{band_svg}{grid_svg}{xtick_svg}{"".join(q_lines)}{line_svg}{latest_dot}{right_labels}'
        f'<line class="cursor" data-chart="val" x1="0" x2="0" y1="{top}" y2="{plot_bottom}"/>'
        f'{"".join(hits_svg)}</svg>'
    )
    figure = (
        f'<figure class="chart"><figcaption>估值副图 · TTM P/E（{esc(val["window_label"])}，{pct_str}{stale_tag} · '
        f'仅展示，不参与判定）</figcaption>{svg}</figure>'
    )
    return figure, tip_data


# --------------------------------------------------------------------------
# Page sections
# --------------------------------------------------------------------------


def _render_header_links(links: dict[str, Path | None], out_path: Path) -> str:
    items = [
        ("regime_md", "完整文字版报告", True),
        ("cycle_html", "周期速览", False),
        ("cycle_bull", "牛市报告", False),
        ("cycle_bear", "熊市报告", False),
        ("nhnl_html", "宽度速览", False),
        ("nhnl_md", "宽度报告", False),
        ("valuation_md", "估值报告", False),
    ]
    out: list[str] = []
    for key, label, primary in items:
        target = links.get(key)
        if target is None:
            continue
        cls = "md-link primary" if primary else "md-link"
        ic = "doc" if not key.endswith("html") else "chart"
        out.append(f'<a class="{cls}" href="{rel_href(target, out_path)}">{icon(ic, 15)}{esc(label)}</a>')
    return f'<div class="links">{"".join(out)}</div>' if out else ""


def _render_scope_badges(snap: dict[str, Any]) -> str:
    idx = snap["index"]
    badges = [f'<span class="badge type">{esc(idx["type"])}指数 · 名义 {idx["nominal_constituents"]} 只</span>']
    for warning in idx.get("scope_warnings") or []:
        badges.append(f'<span class="badge scope-warn">{icon("alert", 13)}{esc(warning)}</span>')
    if idx.get("cyclical_earnings"):
        badges.append('<span class="badge muted">盈利周期股（P/E 分位可能失真）</span>')
    return f'<div class="scope-badges" aria-label="适用范围与样本提示">{"".join(badges)}</div>'


PROMPT_STYLE = {
    br.PROMPT_REAPPEARED_CAPITULATION: ("critical", "m-crit", "alert"),
    br.PROMPT_BREADTH_SUPPORT: ("good-subtle", "m-good", "check"),
    br.PROMPT_NO_BREADTH_SUPPORT: ("subtle", "m-warn", "dash"),
    br.PROMPT_INTERNAL_WEAKNESS: ("warn", "m-warn", "alert"),
    br.PROMPT_BOTTOM_WATCH: ("warn", "m-warn", "alert"),
    br.PROMPT_POSSIBLE_TURN: ("warn", "m-warn", "alert"),
}
DEFAULT_PROMPT_STYLE = ("subtle", "m-warn", "dash")

# Only historically stronger breadth signals earn vivid banner highlights;
# status notes (e.g. pending × P6) and unconfirmed/unverified reads stay low-contrast.
STRONG_PROMPT_CODES = frozenset({
    br.PROMPT_REAPPEARED_CAPITULATION,
    br.PROMPT_BOTTOM_WATCH,
    br.PROMPT_INTERNAL_WEAKNESS,
})


def _prompt_style(prompt_code: str | None) -> tuple[str, str, str]:
    """(banner strip class, matrix cell class, icon) for a build_regime prompt code."""
    return PROMPT_STYLE.get(prompt_code or "", DEFAULT_PROMPT_STYLE)


def _human_nhnl_state(code: str | None) -> str:
    if not code:
        return "无数据"
    short = br.SHORT_STATE_NAMES.get(code, "")
    return f"{short} {code}" if short else code


def _percentile_band_label(pct: float) -> str:
    if pct > 90.0:
        return "极端偏高"
    if pct >= 70.0:
        return "偏高"
    if pct >= 30.0:
        return "中性"
    return "偏低"


def _render_odds_blocks(raw_text: str) -> str:
    """Keep odds-box concise: show headline/key-tracker lines directly, tuck lengthy backstory into a small toggle."""
    lead_lines: list[str] = []
    extra_bullets: list[str] = []

    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("- "):
            item = stripped[2:].strip()
            if item.startswith("**跟踪项") or item.startswith("跟踪项"):
                lead_lines.append(item)
            else:
                extra_bullets.append(item)
        else:
            lead_lines.append(re.sub(r"[。；]?\s*依据如下[：:]\s*$", "。", stripped))

    parts = [f'<p class="odds-p">{inline_md(p)}</p>' for p in lead_lines]
    if extra_bullets:
        items = "".join(f"<li>{inline_md(b)}</li>" for b in extra_bullets)
        parts.append(
            f'<details class="odds-more"><summary>查看历史对照与统计依据（{len(extra_bullets)} 条）</summary>'
            f'<ul class="odds-list">{items}</ul></details>'
        )
    return "".join(parts)


def _render_valuation_strip(val: dict[str, Any]) -> str:
    """Companion explanation for the valuation percentile metric in the top summary panel."""
    if not val["available"]:
        return (
            f'<div class="aux-strip val-strip">{icon("dash", 14)}'
            '<span><strong>估值分位：</strong>暂无数据 · 仅作参考，不改结论</span></div>'
        )
    pe_str = f'P/E {val["latest_pe"]:.1f}x'
    pct = val.get("percentile")
    quantiles = val.get("quantiles") or {}
    if pct is not None:
        band = _percentile_band_label(float(pct))
        med_seg = f'，中位 {quantiles["p50"]:.1f}x' if "p50" in quantiles else ""
        pos_text = f'{val["window_label"]} <strong>{float(pct):.1f}% 分位</strong>（{band}{med_seg}）'
    else:
        pos_text = f'{val["window_label"]}样本不足'
    stale_seg = " · 数据已过期" if val.get("freshness") == "过期" else ""
    cyc_seg = "（周期股需防盈利拐头）" if val.get("cyclical_earnings") else ""
    return (
        f'<div class="aux-strip val-strip">{icon("chart", 14)}'
        f'<span><strong>估值分位：</strong>{esc(pe_str)} · {pos_text} · 仅展示，不改结论'
        f'{esc(cyc_seg)}{esc(stale_seg)}</span></div>'
    )


def _render_conclusion_callout(lines: list[str]) -> str:
    """Render the prominent AI-synthesized conclusion block inside the top verdict box."""
    if not lines:
        return ""
    lead_parts: list[str] = []
    bullets: list[str] = []
    for raw in lines:
        cleaned = re.sub(r"`?[\w.-]+\.(?:md|csv|json)`?", "", raw).strip()
        if not cleaned:
            continue
        if cleaned.startswith("- "):
            bullets.append(cleaned[2:].strip())
        else:
            # Strip redundant leading label since the callout displays a dedicated badge.
            cleaned = re.sub(r"^\*\*(?:一句话总结|核心结论)[：:]\*\*\s*", "", cleaned)
            cleaned = re.sub(r"^(?:一句话总结|核心结论)[：:]\s*", "", cleaned)
            lead_parts.append(cleaned)
    if not lead_parts and not bullets:
        return ""
    lead_html = "".join(f'<p class="conclusion-lead">{inline_md(p)}</p>' for p in lead_parts)
    bullets_html = (
        '<ul class="conclusion-list">' + "".join(f"<li>{inline_md(b)}</li>" for b in bullets) + "</ul>"
        if bullets
        else ""
    )
    return (
        '<div class="ai-conclusion">'
        '<div class="conclusion-head"><span class="conclusion-badge">核心结论</span></div>'
        f"{lead_html}{bullets_html}"
        "</div>"
    )


def _render_status_banner(snap: dict[str, Any], conclusion_lines: list[str] | None = None) -> str:
    cyc, reg, nhnl, val = snap["cycle"], snap["regime"], snap["nhnl"], snap["valuation"]
    state = cyc["state"]
    if state == "bull":
        banner_cls, ic = "bull", "trend-up"
    elif state == "pending":
        banner_cls, ic = "bull pending", "trend-up"
    else:
        banner_cls, ic = "bear", "trend-down"

    primary_action = br.DEFAULT_ACTIONS[state]
    decision_line = reg["decision_line"]
    conclusion_html = _render_conclusion_callout(
        conclusion_lines if conclusion_lines else br.default_conclusion_lines(snap)
    )

    # Auxiliary breadth guidance strip (tiered by signal strength; never overwrites cycle action)
    if not reg["conflict_evaluated"]:
        reason_tag = "无数据" if not nhnl["available"] else "跨周过期"
        aux_strip = (
            f'<div class="aux-strip muted">{icon("dash", 14)}'
            f'<span><strong>宽度辅助：</strong>未判冲突（{reason_tag}）</span></div>'
        )
    elif reg["status"] in ("watch", "active") and reg["prompt"]:
        p_code = reg.get("prompt_code")
        base_cls, _, base_ic = _prompt_style(p_code)
        is_strong = (
            reg["status"] == "active"
            and p_code in STRONG_PROMPT_CODES
            and not reg.get("unverified")
        )
        if reg["status"] == "watch":
            strip_cls, strip_ic, tier_label = "watch-subtle", "dash", "宽度辅助"
        elif reg.get("unverified"):
            strip_cls, strip_ic, tier_label = "subtle", "dash", "宽度辅助"
        elif is_strong:
            strip_cls, strip_ic, tier_label = base_cls, base_ic, "宽度强提示"
        else:
            strip_cls, strip_ic, tier_label = base_cls, base_ic, "宽度辅助"
        unv = " · 未验证" if reg.get("unverified") else ""
        state_lbl = _human_nhnl_state(nhnl.get("reviewed_state"))
        aux_action = reg["action"]
        action_seg = (
            f' · 参考建议：<strong>{esc(aux_action)}</strong>'
            if aux_action and aux_action != primary_action
            else ""
        )
        aux_strip = (
            f'<div class="aux-strip {strip_cls}">{icon(strip_ic, 14)}'
            f'<span><strong>{tier_label}：</strong>{esc(reg["prompt"])}{unv}'
            f'（{esc(state_lbl)}）{action_seg}</span></div>'
        )
    elif reg["relation"] == "一致":
        state_lbl = _human_nhnl_state(nhnl.get("reviewed_state"))
        aux_strip = (
            f'<div class="aux-strip good-subtle">{icon("check", 14)}'
            f'<span><strong>宽度辅助：</strong>宽度与周期一致（{esc(state_lbl)}）</span></div>'
        )
    else:
        state_lbl = _human_nhnl_state(nhnl.get("reviewed_state"))
        aux_strip = (
            f'<div class="aux-strip muted">{icon("dash", 14)}'
            f'<span><strong>宽度辅助：</strong>宽度无信号（{esc(state_lbl)}）</span></div>'
        )

    val_strip = _render_valuation_strip(val)

    notes: list[str] = []
    if reg.get("safety_note"):
        notes.append(f'<p class="banner-note warn-text">{icon("shield", 14)}{esc(reg["safety_note"])}</p>')
    if reg.get("week_in_progress_note"):
        notes.append(f'<p class="banner-note">{icon("alert", 14)}进行中周：{esc(reg["week_in_progress_note"])}</p>')
    if reg.get("filter_note"):
        notes.append(f'<p class="banner-note">{esc(reg["filter_note"])}</p>')
    if reg.get("unverified_note"):
        notes.append(f'<p class="banner-note warn-text">{esc(reg["unverified_note"])}</p>')

    pending_odds_html = ""
    if state == "pending":
        if cyc.get("pending_odds"):
            date_tag = f'数据截至 {esc(cyc["pending_odds_date"])}，' if cyc.get("pending_odds_date") else ""
            pending_odds_html = (
                f'<div class="odds-box">'
                f'<div class="odds-title">待确认反弹结局概率（{date_tag}按周期历史统计，宽度不修正）</div>'
                f'<div class="odds-body">{_render_odds_blocks(cyc["pending_odds"])}</div>'
                f'</div>'
            )
        elif cyc.get("pending_odds_note"):
            clean_note = re.sub(r"\S+\.md\b", "历史周期记录", str(cyc["pending_odds_note"]))
            pending_odds_html = f'<p class="banner-note">{esc(clean_note)}</p>'

    return f"""
<div class="verdict {banner_cls}">
  <div class="verdict-icon">{icon(ic, 30)}</div>
  <div class="verdict-body">
    <div class="verdict-top">
      <div class="verdict-title">{esc(reg["cycle_label"])}<span class="owner-tag">cycle 定牛熊</span></div>
    </div>
    {conclusion_html}
    <div class="verdict-action">按周期：{esc(primary_action)}<span class="action-sep"> · </span><span class="action-line">裁决线：<strong>{esc(decision_line)}</strong></span></div>
    <div class="verdict-strips">
      {aux_strip}
      {val_strip}
    </div>
    {"".join(notes)}
    {pending_odds_html}
  </div>
</div>"""


def _fresh_pill(freshness: str, extra: str = "") -> str:
    cls = "good" if freshness == "最新" else ("warn" if freshness == "过期" else "muted")
    text = f"{freshness}{extra}"
    return f'<span class="fresh {cls}">{esc(text)}</span>'


def _render_reading_cards(snap: dict[str, Any], links: dict[str, Path | None], out_path: Path) -> str:
    cyc, nhnl, val = snap["cycle"], snap["nhnl"], snap["valuation"]
    cur = cyc["current"]
    latest_close = float(cur["latest_close"])

    # Card 1: Cycle (primary)
    cyc_sub_links: list[str] = []
    for k, lbl in (("cycle_html", "周期速览"), ("cycle_bull", "牛市报告"), ("cycle_bear", "熊市报告")):
        if links.get(k):
            cyc_sub_links.append(f'<a href="{rel_href(links[k], out_path)}">{lbl}</a>')
    cyc_state_cls = "bull" if cyc["state"] in ("bull", "pending") else "bear"
    cyc_card = f"""
<article class="card card-primary {cyc_state_cls}">
  <div class="card-head"><span class="card-dim">周期 · 主判定（定牛熊）</span>{_fresh_pill(cyc["freshness"])}</div>
  <div class="card-val {cyc_state_cls}">{esc(br.short_cycle_cell(snap))}</div>
  <div class="card-sub">最新收盘 <strong>{fmt_num(latest_close)}</strong>（{esc(cyc["data_date"])}）</div>
  <div class="card-meta">起点 {esc(cur["start_date"])} · 极值 {fmt_num(float(cur["extreme_close"]))}（{esc(cur["extreme_date"])}）</div>
  {f'<div class="card-warn">{esc(cyc["freshness_note"])}</div>' if cyc.get("freshness_note") else ""}
  <div class="card-foot"><span>日线收盘周期</span>
  {f'<span class="card-links">{" · ".join(cyc_sub_links)}</span>' if cyc_sub_links else ""}</div>
</article>"""

    # Card 2: NH-NL Breadth (auxiliary, de-jargoned, no loud meter bar)
    nhnl_sub_links: list[str] = []
    for k, lbl in (("nhnl_html", "宽度速览"), ("nhnl_md", "宽度报告")):
        if links.get(k):
            nhnl_sub_links.append(f'<a href="{rel_href(links[k], out_path)}">{lbl}</a>')

    if not nhnl["available"]:
        nhnl_body = (
            '<div class="card-val muted">无数据</div>'
            '<div class="card-sub">未找到宽度缓存或报告，不判冲突</div>'
            f'<div class="card-meta">{esc(nhnl.get("skip_reason") or "—")}</div>'
        )
        nhnl_fresh = _fresh_pill("无数据")
    else:
        rev = nhnl["reviewed_state"]
        scr = nhnl["script_state"]
        short_rev = br.SHORT_STATE_NAMES.get(rev, "") or rev
        extra_f = " · 不判冲突" if not nhnl["conflict_evaluated"] else (" · 未走完" if nhnl["week_in_progress"] else "")
        nhnl_fresh = _fresh_pill(nhnl["freshness"], extra_f)
        if nhnl["override_mismatch"]:
            same_txt = "；两种状态结论相同" if nhnl.get("script_same_conclusion") else "；按复核判断"
            state_detail = f"脚本 {scr} / 复核 {rev}（{short_rev}{same_txt}）"
        else:
            state_detail = "脚本与复核一致 · 仅辅助提示拐点"
        ratio_line = ""
        if nhnl.get("latest_ratio") is not None:
            ratio_line = (
                f'周比率 <strong>{fmt_signed(nhnl["latest_ratio"])}</strong> · '
                f'新高 {nhnl["latest_nh"]} / 新低 {nhnl["latest_nl"]}'
            )
        nhnl_body = (
            f'<div class="card-val card-val-aux">{esc(short_rev)} <span class="val-sub">{esc(rev)}</span></div>'
            f'<div class="card-sub">{esc(state_detail)}</div>'
            f'{f"<div class=\"card-meta\">{ratio_line}</div>" if ratio_line else ""}'
            f'<div class="card-meta">数据日期：{esc(nhnl["data_date"] or "—")}</div>'
            + (f'<div class="card-warn">{esc(nhnl["skip_reason"])}</div>' if nhnl.get("skip_reason") else "")
        )

    nhnl_card = f"""
<article class="card card-aux">
  <div class="card-head"><span class="card-dim">宽度 · 辅助参考</span>{nhnl_fresh}</div>
  {nhnl_body}
  <div class="card-foot"><span>成分股 52 周新高/新低</span>
  {f'<span class="card-links">{" · ".join(nhnl_sub_links)}</span>' if nhnl_sub_links else ""}</div>
</article>"""

    # Card 3: Valuation (display only)
    val_link_html = (
        f'<span class="card-links"><a href="{rel_href(links["valuation_md"], out_path)}">估值报告</a></span>'
        if links.get("valuation_md")
        else ""
    )
    if not val["available"]:
        val_body = (
            '<div class="card-val muted">无数据</div>'
            '<div class="card-sub">暂无共用估值缓存</div>'
            f'<div class="card-meta">{esc(br.VALUATION_DISPLAY_ONLY_NOTE)}</div>'
        )
        val_fresh = _fresh_pill("无数据")
    else:
        pct_text = f'{val["percentile"]:.1f}% 分位' if val.get("percentile") is not None else "样本不足"
        val_fresh = _fresh_pill(val["freshness"], " · 仍展示" if val["freshness"] == "过期" else "")
        val_body = (
            f'<div class="card-val card-val-val">{val["latest_pe"]:.1f}x <span class="val-pct">{esc(val["window_label"])} {esc(pct_text)}</span></div>'
            f'<div class="card-sub">估值仅展示，不调整结论或动作</div>'
            f'<div class="card-meta">观测日：{esc(val["data_date"] or "—")}</div>'
            + (f'<div class="card-warn">{esc(val["cyclical_note"])}</div>' if val.get("cyclical_note") else "")
            + (f'<div class="card-warn">{esc(val["freshness_note"])}</div>' if val.get("freshness_note") else "")
        )

    val_card = f"""
<article class="card card-val-card">
  <div class="card-head"><span class="card-dim">估值 · 10年分位（仅展示）</span>{val_fresh}</div>
  {val_body}
  <div class="card-foot"><span>10 年估值序列</span>{val_link_html}</div>
</article>"""

    return f'<div class="cards">{cyc_card}{nhnl_card}{val_card}</div>'


SKILL_ID_RE = re.compile(r"`?(?:monitor-index-cycle|monitor-nhnl-bottom|monitor-index-valuation|monitor-market-regime)`?")


def _sanitize_reader_text(text: str) -> str:
    cleaned = SKILL_ID_RE.sub("价格周期规则", text)
    cleaned = re.sub(r"`?[\w.-]+\.(?:md|csv|json)`?", "", cleaned)
    return cleaned.strip()


def _plain_cache_paths(text: str) -> str:
    """Repo-internal cache paths mean nothing to page readers; name the data instead."""
    return re.sub(r"\s*`output/cache/market-data/index-valuation/`", "估值数据", text)


def _render_takeaways(takeaways: list[tuple[str, str]]) -> str:
    items: list[str] = []
    for i, (head, detail) in enumerate(takeaways, 1):
        clean_head = _sanitize_reader_text(head)
        clean_detail = _sanitize_reader_text(detail) if detail else ""
        detail_html = f'<p class="tk-detail">{inline_md(clean_detail)}</p>' if clean_detail else ""
        items.append(
            f'<li><span class="num">{i}</span>'
            f'<div class="tk-body"><div class="tk-head">{inline_md(clean_head)}</div>{detail_html}</div></li>'
        )
    return f'<h3>一分钟白话速读</h3><ol class="takeaways">{"".join(items)}</ol>'


def _cell_short_label(rule: br.CellRule) -> tuple[str, list[str], str]:
    """Return (short_text, tags, css_kind) for one cell in the 27-cell matrix."""
    tags: list[str] = []
    if rule.requires_two_weeks:
        tags.append("2周")
    if rule.requires_fresh_p5:
        tags.append("新P5")
    if rule.requires_p1_reappear:
        tags.append("再现")
    if rule.unverified_sample:
        tags.append("未验证")

    if rule.prompt_code:
        short = "再次投降" if rule.prompt_code == br.PROMPT_REAPPEARED_CAPITULATION else rule.prompt
        return short or rule.prompt_code, tags, _prompt_style(rule.prompt_code)[1]
    if rule.relation == "一致":
        return "一致", tags, "m-good"
    return "无信号", tags, "m-none"


def _render_rule_matrix(snap: dict[str, Any]) -> str:
    conflict = br.conflict_items(snap)
    cyc_state = snap["cycle"]["state"]
    nhnl = snap["nhnl"]
    reg = snap["regime"]
    evaluated = reg["conflict_evaluated"]
    active_nhnl = nhnl["reviewed_state"] if evaluated else None
    script_nhnl = (
        nhnl["script_state"]
        if (evaluated and nhnl.get("override_mismatch"))
        else None
    )

    headers = "".join(
        f'<th scope="col" title="{esc(br.SHORT_STATE_NAMES[s])}">'
        f'{esc(br.SHORT_STATE_NAMES[s].replace("宽度", ""))}<span class="th-sub">{esc(s)}</span></th>'
        for s in br.NHNL_STATES
    )

    rows_html: list[str] = []
    for c_key in ("bull", "pending", "bear"):
        row_cls = "row-active" if c_key == cyc_state else ""
        row_label = br.CYCLE_LABELS[c_key]
        row_badge = '<span class="row-tag">当前</span>' if (c_key == cyc_state and not evaluated) else ""
        cells: list[str] = [f'<th scope="row" class="row-head">{esc(row_label)}{row_badge}</th>']
        for n_key in br.NHNL_STATES:
            rule = br.CONFLICT_MATRIX[(c_key, n_key)]
            text, tags, kind_cls = _cell_short_label(rule)
            cls_list = ["mcell", kind_cls]
            markers: list[str] = []
            if c_key == cyc_state and n_key == active_nhnl:
                cls_list.append("cell-current")
                if reg["status"] == "watch":
                    markers.append('<span class="m-badge watch">当前·待观察</span>')
                elif reg.get("filtered_reason"):
                    markers.append('<span class="m-badge filtered">当前·已过滤</span>')
                else:
                    markers.append('<span class="m-badge now">当前</span>')
            elif c_key == cyc_state and n_key == script_nhnl:
                cls_list.append("cell-script")
                markers.append('<span class="m-badge script">脚本</span>')
            tag_html = "".join(f'<span class="m-tag">{esc(t)}</span>' for t in tags)
            tip_text = f"{row_label} × {n_key}：{rule.prompt or rule.relation}"
            if rule.action:
                tip_text += f" → {rule.action}（裁决线：{rule.decision_line}）"
            cells.append(
                f'<td class="{" ".join(cls_list)}" title="{esc(tip_text)}">'
                f'{"".join(markers)}<div class="m-txt">{esc(text)}</div>'
                f'{f"<div class=\"m-tags\">{tag_html}</div>" if tag_html else ""}</td>'
            )
        rows_html.append(f'<tr class="{row_cls}">{"".join(cells)}</tr>')

    if evaluated:
        hit_label = f'{br.CYCLE_LABELS[cyc_state]} × {_human_nhnl_state(active_nhnl)}'
        hit_outcome = reg["prompt"] or (reg["relation"] if reg["relation"] == "一致" else "无信号")
        summary_tail = f'当前命中：{hit_label} → {hit_outcome}'
        status_caption = (
            f'当前命中 <strong>{esc(hit_label)}</strong>'
            + (f'（脚本判定 <code>{esc(script_nhnl)}</code> 以虚线框标出，按人工复核判断）' if script_nhnl else "")
            + (f' · {esc(reg["filter_note"])}' if reg.get("filter_note") else "")
        )
    else:
        reason = "无数据" if not nhnl["available"] else "跨周过期"
        summary_tail = f'当前处于 {br.CYCLE_LABELS[cyc_state]}，宽度{reason}，未判冲突'
        status_caption = f'当前处于 <strong>{esc(br.CYCLE_LABELS[cyc_state])}</strong>，宽度{esc(reason)}，未定位具体宽度格，不判冲突。'

    return f"""
<details class="matrix-appendix">
  <summary>
    <span class="appendix-title">附录：冲突规则矩阵（27 格全定义）</span>
    <span class="appendix-sub">{esc(summary_tail)} · 点击展开核对</span>
  </summary>
  <div class="appendix-body">
    {_bullet_box("冲突解读（当前格）", conflict) if conflict else ""}
    <p class="matrix-note">{status_caption}</p>
    <div class="matrix-wrap">
      <table class="matrix">
        <thead><tr><th class="corner">cycle \\ 宽度</th>{headers}</tr></thead>
        <tbody>{"".join(rows_html)}</tbody>
      </table>
    </div>
  </div>
</details>"""


def _render_price_ladder(snap: dict[str, Any]) -> str:
    ladder = snap["ladder"]
    max_abs = max((abs(r["distance_pct"]) for r in ladder if not r["is_latest"]), default=1.0) or 1.0
    rows: list[str] = []
    for r in ladder:
        is_latest = bool(r["is_latest"])
        dist_str = "—" if is_latest else fmt_pct(r["distance_pct"])
        dist_cls = "latest" if is_latest else ("up" if r["distance_pct"] >= 0 else "down")
        bar_w = 0.0 if is_latest else min(abs(r["distance_pct"]) / max_abs * 100.0, 100.0)
        kind_cls = "k-now" if r["kind"] == "现价" else ("k-cycle" if r["kind"] == "cycle" else "k-val")
        bar_html = (
            '<span class="dist-bar-wrap"><span class="dist-bar-dot"></span></span>'
            if is_latest
            else f'<span class="dist-bar-wrap"><span class="dist-bar {dist_cls}" style="width:{bar_w:.1f}%"></span></span>'
        )
        rows.append(
            f'<tr class="{"ladder-latest" if is_latest else ""}">'
            f'<td class="num-col">{fmt_num(r["level"])}</td>'
            f'<td class="dist-col {dist_cls}"><span>{dist_str}</span>{bar_html}</td>'
            f'<td><span class="kind-pill {kind_cls}">{esc(r["kind"])}</span></td>'
            f'<td class="meaning-col"><strong>{esc(r["label"])}</strong>：{esc(r["meaning"])}</td></tr>'
        )

    settle_html = ""
    if snap.get("settle_date"):
        settle_html = (
            f'<p class="ladder-note"><strong>转牛观察日：</strong><code>{esc(snap["settle_date"])}</code>'
            f'（此后再创本轮新高也确认升级为新牛市）</p>'
        )

    review_items = "".join(f"<li>{inline_md(item)}</li>" for item in map(_plain_cache_paths, br.next_review_items(snap)))

    return f"""
<h3>关键价位梯子</h3>
<div class="table-wrap">
  <table class="ladder">
    <thead><tr><th>点位</th><th>较最新收盘</th><th>维度</th><th>含义 / 触发后果</th></tr></thead>
    <tbody>{"".join(rows)}</tbody>
  </table>
</div>
{settle_html}
<p class="ladder-note">估值分位点位公式：<code>P/E 观测日收盘 × 目标分位 P/E ÷ 观测 P/E</code>（假设盈利不变，仅展示）。</p>
<div class="sub-box">
  <div class="sub-box-title">下次复查条件</div>
  <ul class="bullet-list">{review_items}</ul>
</div>"""


def _render_breadth_section(
    snap: dict[str, Any],
    breadth_html: str,
    breadth_weeks: pd.DataFrame | None,
) -> str:
    """Auxiliary NH-NL breadth section: concise data summary strip + weekly chart + non-price triggers."""
    nhnl = snap["nhnl"]
    n_uni = nhnl.get("n_universe") or snap["index"]["nominal_constituents"]
    eq = bn.abs_thresholds(n_uni)

    if not nhnl["available"]:
        summary_html = (
            '<div class="nhnl-summary empty">'
            '<div class="ns-item"><span class="ns-k">宽度状态</span><strong class="ns-v muted">无数据</strong>'
            f'<span class="ns-s">{esc(nhnl.get("skip_reason") or "未找到宽度缓存或报告，不判冲突")}</span></div>'
            '</div>'
        )
    else:
        rev = nhnl["reviewed_state"]
        scr = nhnl["script_state"]
        state_title = _human_nhnl_state(rev)
        if nhnl["override_mismatch"]:
            state_sub = f"脚本 {scr} / 复核 {rev}（按复核）"
        elif not nhnl["conflict_evaluated"]:
            state_sub = "跨周过期 · 不判冲突"
        elif nhnl["week_in_progress"]:
            state_sub = f"截至 {nhnl['data_date']} · 本周未走完"
        else:
            state_sub = f"截至 {nhnl['data_date']} · 脚本与复核一致"

        latest_ratio = nhnl.get("latest_ratio")
        if latest_ratio is not None:
            nh_val = f'{nhnl["latest_nh"]} / {nhnl["latest_nl"]} 家次'
            nh_sub = f'样本 {n_uni} 只（新高 / 新低）'
            ratio_val = fmt_signed(float(latest_ratio))

            # Recent 4-week range & previous week comparison when weekly series is available
            ratio_sub_parts: list[str] = []
            if breadth_weeks is not None and len(breadth_weeks) >= 2:
                prev_r = float(breadth_weeks["ratio"].iloc[-2])
                delta_r = float(latest_ratio) - prev_r
                ratio_sub_parts.append(f"较上周 {fmt_signed(delta_r)}")
            if breadth_weeks is not None and not breadth_weeks.empty:
                r4 = breadth_weeks["ratio"].tail(4)
                ratio_sub_parts.append(f"近4周 {fmt_signed(float(r4.min()))} ~ {fmt_signed(float(r4.max()))}")
            ratio_sub = " · ".join(ratio_sub_parts) if ratio_sub_parts else "5 日滚动净值比率"

            r_num = float(latest_ratio)
            if r_num >= bn.RATIO_BULL_CONFIRM:
                gap_val = "已达宽度确认线"
            elif r_num <= bn.RATIO_CAPITULATION:
                gap_val = "已触及投降线"
            else:
                to_confirm = bn.RATIO_BULL_CONFIRM - r_num
                to_cap = r_num - bn.RATIO_CAPITULATION
                gap_val = f"距确认差 {to_confirm:.3f} · 距投降 {to_cap:.3f}"
            gap_sub = (
                f'确认 {fmt_signed(bn.RATIO_BULL_CONFIRM)}（≈+{eq["bull_confirm"]:.0f}） · '
                f'投降 {fmt_signed(bn.RATIO_CAPITULATION)}（≈{eq["capitulation"]:.0f}）'
            )
        else:
            nh_val = "—"
            nh_sub = f"样本 {n_uni} 只（读自报告，无 CSV 明细）"
            ratio_val = "—"
            ratio_sub = "缺少 nhnl_daily CSV"
            gap_val = "—"
            gap_sub = (
                f'确认 {fmt_signed(bn.RATIO_BULL_CONFIRM)}（≈+{eq["bull_confirm"]:.0f}） · '
                f'投降 {fmt_signed(bn.RATIO_CAPITULATION)}（≈{eq["capitulation"]:.0f}）'
            )

        summary_html = f"""
<div class="nhnl-summary" aria-label="NH-NL 宽度简述数据">
  <div class="ns-item"><span class="ns-k">当前宽度状态</span><strong class="ns-v">{esc(state_title)}</strong><span class="ns-s">{esc(state_sub)}</span></div>
  <div class="ns-item"><span class="ns-k">本周新高 / 新低</span><strong class="ns-v">{esc(nh_val)}</strong><span class="ns-s">{esc(nh_sub)}</span></div>
  <div class="ns-item"><span class="ns-k">周宽度比率</span><strong class="ns-v">{esc(ratio_val)}</strong><span class="ns-s">{esc(ratio_sub)}</span></div>
  <div class="ns-item"><span class="ns-k">距关键阈值</span><strong class="ns-v">{esc(gap_val)}</strong><span class="ns-s">{esc(gap_sub)}</span></div>
</div>"""

    triggers = nhnl.get("non_price_triggers") or []
    trig_items = (
        "".join(f"<li>{inline_md(t)}</li>" for t in triggers)
        if triggers
        else '<li class="muted">无数据（暂无宽度触发器）</li>'
    )

    return f"""
<h3>宽度辅助参考（NH-NL）</h3>
{summary_html}
<div class="aux-chart-wrap">
  {breadth_html}
</div>
<div class="sub-box compact-box">
  <div class="sub-mini-title">NH-NL 非点位触发条件</div>
  <ul class="bullet-list compact">{trig_items}</ul>
</div>"""


def _bullet_box(title: str, items: list[str]) -> str:
    lis = "".join(f"<li>{inline_md(item)}</li>" for item in items)
    return f'<div class="sub-box"><div class="sub-box-title">{esc(title)}</div><ul class="bullet-list">{lis}</ul></div>'


def render_page(
    snap: dict[str, Any],
    *,
    chart_series: dict[str, Any],
    links: dict[str, Path | None],
    out_path: Path,
    takeaways: list[tuple[str, str]] | None = None,
    conclusion: list[str] | None = None,
) -> str:
    idx = snap["index"]
    cyc = snap["cycle"]
    used_takeaways = takeaways if takeaways else takeaways_from_snapshot(snap)

    price_html, price_tip = render_price_chart(snap, chart_series["prices"], chart_series["cycles"])
    breadth_html, breadth_tip = render_breadth_chart(snap, chart_series["breadth_weeks"])
    val_html, val_tip = render_valuation_chart(snap, chart_series["val_points"], chart_series["val_quantiles"])

    payload = json.dumps(
        {"price": price_tip, "breadth": breadth_tip, "val": val_tip},
        ensure_ascii=False,
    ).replace("</", "<\\/")

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(idx["name"])}（{esc(idx["code"])}）周期判断速览 {esc(snap["analysis_date"])}</title>
<style>{CSS}</style>
</head>
<body>
<main>
  <p class="eyebrow">周期判断速览 · cycle 定牛熊 · NH-NL 辅助提示拐点 · 估值仅展示 · 不打分</p>
  <section class="panel">
    <header class="panel-head">
      <div>
        <h1>{esc(idx["name"])}（{esc(idx["code"])}）周期判断</h1>
        <p class="meta">分析 {esc(snap["analysis_date"])} · 行情截至 {esc(cyc["data_date"])} · 类型：{esc(idx["type"])} · 名义成分 {idx["nominal_constituents"]} 只</p>
        {_render_scope_badges(snap)}
      </div>
      {_render_header_links(links, out_path)}
    </header>
    {_render_reading_cards(snap, links, out_path)}
    {_render_status_banner(snap, conclusion)}
    {_render_takeaways(used_takeaways)}
    <h3>价格与估值走势（cycle 周期 · 10年 P/E 分位）</h3>
    <div class="charts">
      {price_html}
      {val_html}
    </div>
    {_render_price_ladder(snap)}
    {_render_breadth_section(snap, breadth_html, chart_series["breadth_weeks"])}
    {_render_rule_matrix(snap)}
  </section>
  <footer>
    口径：cycle 定牛熊（收盘价 ±20% 反转 + 180 天失败反弹作废）；NH-NL 仅辅助提示拐点（不独立宣称牛熊，不修改作废概率）；估值 10 年分位仅展示，不打分、不调整结论或动作。<br>
    本报告为公开数据的客观汇总与规则提示，不构成投资建议。
  </footer>
</main>
<div id="tip" role="tooltip"></div>
<script type="application/json" id="regime-data">{payload}</script>
<script>{JS}</script>
</body>
</html>
"""


CSS = """
:root{color-scheme:light;--bg:#f6f6f4;--surface:#ffffff;--surface-alt:#fafaf8;--text:#191919;--muted:#666666;--line:#e3e3e0;
--bull:#257de0;--bear:#ec4647;--pos:#257de0;--neg:#ec4647;--val:#6d5bd0;
--good:#0aac23;--good-ink:#006c10;--warning:#fbb315;--warn-ink:#8a5a00;--critical:#dc3c3d;--crit-ink:#b42324;--neutral:#8a8a8a}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#111111;--surface:#191919;--surface-alt:#212121;--text:#efefef;--muted:#9c9c9c;--line:#2e2e2e;
--bull:#338ced;--bear:#eb6263;--pos:#338ced;--neg:#eb6263;--val:#9a8cf2;
--good-ink:#3ccf55;--warn-ink:#fbb315;--crit-ink:#f07071}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Segoe UI",sans-serif}
main{max-width:1120px;margin:0 auto;padding:24px 20px 48px}
.eyebrow{margin:0;color:var(--muted);font-size:13px}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:22px;margin-top:10px}
.panel-head{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;flex-wrap:wrap}
.panel-head h1{margin:0;font-size:22px;line-height:1.3}
.meta{margin:3px 0 0;color:var(--muted);font-size:13px}
.scope-badges{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.badge{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:999px;font-size:12px;border:1px solid var(--line);color:var(--text);background:var(--surface-alt)}
.badge.scope-warn{border-color:color-mix(in srgb,var(--warning) 75%,var(--line));background:color-mix(in srgb,var(--warning) 14%,transparent);color:var(--warn-ink);font-weight:600}
.badge.muted{color:var(--muted)}
.links{display:flex;flex-wrap:wrap;gap:6px;justify-content:flex-end}
.md-link{display:inline-flex;align-items:center;gap:5px;padding:6px 10px;border-radius:8px;border:1px solid var(--line);color:var(--text);text-decoration:none;font-size:13px;white-space:nowrap}
.md-link.primary{border-color:color-mix(in srgb,var(--bull) 55%,var(--line));font-weight:600}
.md-link:hover{border-color:var(--bull);color:var(--bull)}
.icon{flex:none;vertical-align:-3px}
.verdict{display:flex;gap:14px;margin:16px 0;padding:15px 16px;border-radius:12px;border-left:5px solid var(--neutral);background:color-mix(in srgb,var(--neutral) 8%,transparent)}
.verdict.bull{border-color:var(--bull);background:color-mix(in srgb,var(--bull) 9%,transparent)}
.verdict.bear{border-color:var(--bear);background:color-mix(in srgb,var(--bear) 9%,transparent)}
.verdict.pending{border-left-style:dashed}
.verdict-icon{color:var(--muted);padding-top:2px}.verdict.bull .verdict-icon{color:var(--bull)}.verdict.bear .verdict-icon{color:var(--crit-ink)}
.verdict-body{flex:1;min-width:0}
.verdict-top{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px}
.verdict-title{font-size:21px;font-weight:700;display:inline-flex;align-items:center;gap:8px}
.owner-tag{font-size:11px;font-weight:500;padding:1px 7px;border-radius:999px;border:1px solid var(--line);color:var(--muted);background:var(--surface)}
.ai-conclusion{margin:10px 0 12px;padding:12px 14px;border-radius:10px;background:var(--surface);border:1.5px solid color-mix(in srgb,var(--bull) 45%,var(--line));box-shadow:0 2px 10px rgba(0,0,0,.04)}
.verdict.bear .ai-conclusion{border-color:color-mix(in srgb,var(--bear) 45%,var(--line))}
.conclusion-head{margin-bottom:6px}
.conclusion-badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;letter-spacing:.02em;background:var(--bull);color:#fff}
.verdict.bear .conclusion-badge{background:var(--bear)}
.conclusion-lead{margin:0;font-size:15.5px;line-height:1.65;color:var(--text)}
.conclusion-list{margin:8px 0 0;padding-left:18px;display:grid;gap:4px;font-size:13.5px;line-height:1.55;color:var(--muted)}
.conclusion-list strong{color:var(--text)}
.verdict-action{margin-top:6px;font-size:14.5px;font-weight:650;line-height:1.5}
.action-sep{color:var(--muted);font-weight:400}
.action-line{font-weight:500;color:var(--muted)}.action-line strong{color:var(--text)}
.verdict-strips{display:grid;gap:6px;margin-top:8px}
.aux-strip{padding:7px 11px;border-radius:8px;border:1px solid var(--line);background:var(--surface);font-size:13px;color:var(--muted);display:flex;align-items:flex-start;gap:6px;line-height:1.5}
.aux-strip strong{color:var(--text)}
.aux-strip.val-strip{border-color:color-mix(in srgb,var(--val) 32%,var(--line));background:color-mix(in srgb,var(--val) 5%,var(--surface));color:var(--muted)}
.aux-strip.val-strip strong{color:var(--text)}
.aux-strip.warn{border-color:color-mix(in srgb,var(--warning) 80%,var(--line));background:color-mix(in srgb,var(--warning) 14%,var(--surface));color:var(--warn-ink)}
.aux-strip.warn strong{color:var(--warn-ink)}
.aux-strip.critical{border-color:color-mix(in srgb,var(--critical) 80%,var(--line));background:color-mix(in srgb,var(--critical) 14%,var(--surface));color:var(--crit-ink)}
.aux-strip.critical strong{color:var(--crit-ink)}
.aux-strip.subtle{border-color:var(--line);background:var(--surface-alt);color:var(--muted)}
.aux-strip.watch-subtle{border-color:var(--line);border-style:dashed;background:var(--surface-alt);color:var(--muted)}
.aux-strip.good-subtle{border-color:color-mix(in srgb,var(--good) 40%,var(--line));background:color-mix(in srgb,var(--good) 6%,var(--surface));color:var(--good-ink)}
.aux-strip.muted{border-color:transparent;background:color-mix(in srgb,var(--text) 4%,transparent);color:var(--muted)}
.banner-note{margin:6px 0 0;font-size:13px;color:var(--muted);display:flex;align-items:flex-start;gap:6px}
.banner-note.warn-text{color:var(--warn-ink);font-weight:500}
.odds-box{margin-top:8px;padding:9px 12px;border-radius:8px;background:var(--surface);border:1px solid var(--line);font-size:13px;color:var(--muted)}
.odds-title{font-weight:650;color:var(--text);margin-bottom:4px}
.odds-body{display:grid;gap:3px}
.odds-p{margin:1px 0;color:var(--text);line-height:1.5}
.odds-more{margin-top:4px;font-size:12.5px;color:var(--muted)}
.odds-more>summary{cursor:pointer;color:var(--bull);font-weight:500}
.odds-list{margin:6px 0 2px;padding-left:18px;display:grid;gap:3px;line-height:1.5;color:var(--muted)}
.cards{display:grid;grid-template-columns:1.25fr 1fr 1.15fr;gap:12px;margin:14px 0}
.card{display:flex;flex-direction:column;gap:4px;padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:var(--surface-alt)}
.card-primary{background:var(--surface);border-left:4px solid var(--bull)}
.card-primary.bear{border-left-color:var(--bear)}
.card-val-card{background:var(--surface);border-left:4px solid var(--val)}
.card-aux{opacity:.95}
.card-head{display:flex;justify-content:space-between;align-items:center;gap:8px}
.card-dim{font-size:13px;font-weight:600;color:var(--muted)}
.fresh{font-size:11px;padding:1px 7px;border-radius:999px;font-weight:600;white-space:nowrap}
.fresh.good{background:color-mix(in srgb,var(--good) 14%,transparent);color:var(--good-ink)}
.fresh.warn{background:color-mix(in srgb,var(--warning) 18%,transparent);color:var(--warn-ink)}
.fresh.muted{background:var(--line);color:var(--muted)}
.card-val{font-size:21px;font-weight:700;line-height:1.3;margin-top:2px;font-variant-numeric:tabular-nums}
.card-val.card-val-aux{font-size:18px;font-weight:650}
.card-val.card-val-val{font-size:20px;font-weight:700}
.card-val.bull{color:var(--bull)}.card-val.bear{color:var(--crit-ink)}.card-val.muted{color:var(--muted)}
.val-sub{font-size:13px;font-weight:500;color:var(--muted)}
.val-pct{font-size:14px;font-weight:650;color:var(--val)}
.card-sub{font-size:13px;color:var(--text)}.card-meta{font-size:12px;color:var(--muted);font-variant-numeric:tabular-nums}
.card-warn{font-size:12px;color:var(--warn-ink);margin-top:2px}
.card-foot{margin-top:auto;padding-top:8px;border-top:1px solid var(--line);display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:12px;color:var(--muted);flex-wrap:wrap}
.card-links a{color:var(--bull);text-decoration:none}.card-links a:hover{text-decoration:underline}
h3{font-size:16px;margin:22px 0 10px}
.takeaways{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.takeaways li{display:flex;gap:10px;align-items:flex-start;padding:10px 12px;border:1px solid var(--line);border-radius:9px;background:var(--surface-alt)}
.num{flex:none;width:21px;height:21px;border-radius:50%;background:var(--text);color:var(--surface);font-size:11.5px;display:flex;align-items:center;justify-content:center;margin-top:1px}
.tk-body{flex:1;min-width:0}
.tk-head{font-weight:650;font-size:14px;line-height:1.45}
.tk-detail{margin:3px 0 0;color:var(--muted);font-size:13px;line-height:1.5}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.9em;padding:1px 4px;border-radius:4px;background:var(--surface-alt);border:1px solid var(--line)}
.charts{display:grid;gap:14px}
.aux-chart-wrap .chart{background:var(--surface-alt)}
.nhnl-summary{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:0 0 12px}
.nhnl-summary.empty{grid-template-columns:1fr}
.ns-item{display:flex;flex-direction:column;gap:2px;padding:10px 12px;border:1px solid var(--line);border-radius:9px;background:var(--surface-alt);font-variant-numeric:tabular-nums}
.ns-k{font-size:11px;color:var(--muted);font-weight:600}
.ns-v{font-size:15px;font-weight:700;color:var(--text);line-height:1.35}
.ns-v.muted{color:var(--muted)}
.ns-s{font-size:11px;color:var(--muted);line-height:1.4}
.chart{margin:0;padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:var(--surface)}
.chart figcaption{font-size:13px;color:var(--muted);margin-bottom:4px;font-weight:500}
.chart>svg{width:100%;height:auto;display:block;overflow:visible}
.empty-box{display:flex;align-items:center;justify-content:center;gap:8px;min-height:84px;border-radius:8px;border:1px dashed var(--line);color:var(--muted);font-size:14px;background:var(--surface-alt)}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--muted);margin:0 0 6px}
.sw{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:5px;vertical-align:-2px}
.sw.bull{background:color-mix(in srgb,var(--bull) 22%,var(--surface));border:1.5px solid var(--bull)}
.sw.bear{background:color-mix(in srgb,var(--bear) 22%,var(--surface));border:1.5px solid var(--bear)}
.sw.pending{background:transparent;border:1.5px dashed var(--bull)}
.sw.dash-line{width:14px;height:0;border-top:2px dashed var(--muted);vertical-align:3px;border-radius:0}
.band.bull{fill:color-mix(in srgb,var(--bull) 11%,transparent)}.band.bear{fill:color-mix(in srgb,var(--bear) 11%,transparent)}
.band.pending{fill:color-mix(in srgb,var(--bull) 6%,transparent);stroke:var(--bull);stroke-dasharray:3 3;stroke-width:1}
.iqr-band{fill:color-mix(in srgb,var(--val) 11%,transparent)}
.grid{stroke:var(--line);stroke-width:1}.grid.faint{stroke-opacity:.55}.axis{stroke:var(--muted);stroke-width:1}
.tick{fill:var(--muted);font-size:11px;font-variant-numeric:tabular-nums}
.pline{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}.pline.bull{stroke:var(--bull)}.pline.pending{stroke:var(--bull)}.pline.bear{stroke:var(--bear)}
.val-line{fill:none;stroke:var(--val);stroke-width:2;stroke-linejoin:round}
.latest-dot{fill:var(--text);stroke:var(--surface);stroke-width:2}
.bar-pos{fill:var(--pos)}.bar-neg{fill:var(--neg)}
.level-line{stroke-width:1.3;stroke-dasharray:4 4}
.level-line.line-bull{stroke:var(--bull)}.level-line.line-bear{stroke:var(--bear)}.level-line.line-val{stroke:var(--val)}.level-line.line-muted{stroke:var(--muted)}
.leader{fill:none;stroke-width:1;opacity:.65}
.leader.line-bull{stroke:var(--bull)}.leader.line-bear{stroke:var(--bear)}.leader.line-val{stroke:var(--val)}.leader.line-muted{stroke:var(--muted)}.leader.line-latest{stroke:var(--text)}
.rlabel{font-size:11px;font-variant-numeric:tabular-nums;fill:var(--text)}
.rlabel.line-bull{fill:var(--bull);font-weight:600}.rlabel.line-bear{fill:var(--crit-ink);font-weight:600}.rlabel.line-val{fill:var(--val);font-weight:600}
.rlabel.line-muted{fill:var(--muted)}.rlabel.line-latest{fill:var(--text);font-weight:700}
.hit{fill:transparent;cursor:crosshair}.cursor{stroke:var(--text);stroke-width:1;opacity:0;pointer-events:none}
.matrix-appendix{margin-top:20px;border:1px solid var(--line);border-radius:10px;background:var(--surface-alt)}
.matrix-appendix>summary{cursor:pointer;padding:11px 14px;display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;list-style:none;font-size:13px;color:var(--muted)}
.matrix-appendix>summary::-webkit-details-marker{display:none}
.matrix-appendix>summary::before{content:"▸";display:inline-block;margin-right:6px;transition:transform .15s ease;color:var(--muted)}
.matrix-appendix[open]>summary::before{transform:rotate(90deg)}
.appendix-title{font-weight:650;color:var(--text);margin-right:auto}
.appendix-sub{font-size:12px;color:var(--muted)}
.appendix-body{padding:4px 14px 14px;border-top:1px solid var(--line)}
.appendix-body .sub-box{margin-top:10px;background:var(--surface)}
.matrix-note{margin:12px 0 8px;font-size:13px;color:var(--muted)}.matrix-note strong{color:var(--text)}
.matrix-wrap,.table-wrap{overflow-x:auto}
table.matrix{width:100%;min-width:780px;border-collapse:separate;border-spacing:4px;font-size:12px}
table.matrix th{padding:6px 5px;text-align:center;color:var(--muted);font-weight:600;border-bottom:1px solid var(--line)}
table.matrix th.corner{text-align:left;min-width:118px}
.th-sub{display:block;font-size:10px;font-weight:400;opacity:.85}
th.row-head{text-align:left;padding:8px 8px;background:var(--surface-alt);border:1px solid var(--line);border-radius:7px;color:var(--text);white-space:nowrap}
tr.row-active th.row-head{border-color:var(--bull);background:color-mix(in srgb,var(--bull) 9%,var(--surface))}
.row-tag{display:inline-block;margin-left:6px;padding:0 5px;border-radius:4px;font-size:10px;background:var(--bull);color:#fff}
td.mcell{text-align:center;vertical-align:middle;padding:7px 4px;border-radius:7px;border:1px solid var(--line);line-height:1.3}
td.m-none{background:var(--surface-alt);color:var(--muted)}
td.m-good{background:color-mix(in srgb,var(--good) 10%,var(--surface));color:var(--good-ink)}
td.m-warn{background:color-mix(in srgb,var(--warning) 13%,var(--surface));color:var(--warn-ink)}
td.m-crit{background:color-mix(in srgb,var(--critical) 12%,var(--surface));color:var(--crit-ink)}
td.cell-current{border:2px solid var(--text);box-shadow:0 0 0 2px color-mix(in srgb,var(--bull) 28%,transparent);font-weight:700}
td.cell-script{border:2px dashed var(--text)}
.m-badge{display:inline-block;margin-bottom:3px;padding:0 5px;border-radius:4px;font-size:10px;font-weight:700;line-height:1.5}
.m-badge.now{background:var(--text);color:var(--surface)}
.m-badge.watch{background:var(--warning);color:#191919}
.m-badge.filtered{background:var(--muted);color:#fff}
.m-badge.script{background:var(--line);color:var(--text)}
.m-tags{display:flex;flex-wrap:wrap;justify-content:center;gap:3px;margin-top:3px}
.m-tag{font-size:10px;padding:0 4px;border-radius:4px;background:color-mix(in srgb,var(--text) 8%,transparent);color:var(--muted);font-weight:500}
table.ladder{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
table.ladder th,table.ladder td{padding:7px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:middle}
table.ladder th:first-child,table.ladder td.num-col{text-align:right;white-space:nowrap;font-weight:600}
table.ladder td.dist-col{white-space:nowrap;min-width:130px}
table.ladder td.dist-col.up{color:var(--good-ink)}table.ladder td.dist-col.down{color:var(--crit-ink)}
.dist-bar-wrap{display:inline-block;width:54px;height:6px;margin-left:8px;border-radius:3px;background:var(--line);vertical-align:middle;position:relative;overflow:hidden}
.dist-bar{display:block;height:100%;border-radius:3px}.dist-bar.up{background:var(--bull)}.dist-bar.down{background:var(--bear)}
.dist-bar-dot{display:block;width:6px;height:6px;margin:0 auto;border-radius:50%;background:var(--text)}
tr.ladder-latest td{background:color-mix(in srgb,var(--bull) 8%,transparent)}
.kind-pill{display:inline-block;padding:1px 7px;border-radius:999px;font-size:12px;font-weight:600;white-space:nowrap}
.kind-pill.k-now{background:var(--text);color:var(--surface)}
.kind-pill.k-cycle{background:color-mix(in srgb,var(--bull) 14%,transparent);color:var(--bull)}
.kind-pill.k-val{background:color-mix(in srgb,var(--val) 14%,transparent);color:var(--val)}
.ladder-note{margin:8px 0 0;font-size:13px;color:var(--muted)}
.sub-box{margin-top:14px;padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:var(--surface-alt)}
.sub-box.compact-box{margin-top:10px;padding:10px 12px}
.sub-box-title{font-size:14px;font-weight:650;margin-bottom:6px}
.sub-mini-title{font-size:12px;font-weight:600;color:var(--muted);margin-bottom:4px}
.bullet-list{margin:0;padding-left:18px;font-size:14px;display:grid;gap:4px}
.bullet-list.compact{font-size:13px;color:var(--muted);gap:3px}
.bullet-list li.muted{color:var(--muted);list-style:none;margin-left:-18px}
#tip{position:fixed;pointer-events:none;z-index:9;display:none;max-width:260px;padding:8px 10px;border-radius:8px;background:var(--surface);border:1px solid var(--line);box-shadow:0 4px 16px rgba(0,0,0,.15);font-size:13px;line-height:1.5;font-variant-numeric:tabular-nums}
footer{margin-top:24px;color:var(--muted);font-size:13px}
@media (max-width:860px){.cards{grid-template-columns:1fr}.takeaways{grid-template-columns:1fr}.nhnl-summary{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:520px){.nhnl-summary{grid-template-columns:1fr}}
@media (max-width:640px){.panel{padding:16px}.links{justify-content:flex-start}}
"""

JS = """
const DATA = JSON.parse(document.getElementById('regime-data').textContent);
const tip = document.getElementById('tip');
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmtSigned = v => (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(3);
document.querySelectorAll('.hit').forEach(el => {
  const ch = el.dataset.chart, i = +el.dataset.i, x = +el.dataset.x;
  el.addEventListener('mouseenter', () => {
    const d = (DATA[ch] || [])[i];
    if (!d) return;
    document.querySelectorAll(`.cursor[data-chart="${ch}"]`).forEach(c => {
      c.setAttribute('x1', x); c.setAttribute('x2', x); c.style.opacity = .35;
    });
    if (ch === 'price') {
      tip.innerHTML = `<b>${esc(d.d)}</b><br>收盘 ${Number(d.v).toLocaleString()}` + (d.p ? `<br>阶段：${esc(d.p)}` : '');
    } else if (ch === 'breadth') {
      tip.innerHTML = `<b>${esc(d.w)} 当周</b><br>新高 ${d.nh} · 新低 ${d.nl}<br>周比率 ${fmtSigned(d.r)}`;
    } else if (ch === 'val') {
      tip.innerHTML = `<b>${esc(d.d)}</b><br>TTM P/E ${Number(d.pe).toFixed(1)}x`;
    }
    tip.style.display = 'block';
  });
  el.addEventListener('mousemove', e => {
    tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + 'px';
    tip.style.top = (e.clientY + 14) + 'px';
  });
  el.addEventListener('mouseleave', () => {
    tip.style.display = 'none';
    document.querySelectorAll('.cursor').forEach(c => c.style.opacity = 0);
  });
});
"""


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", type=Path, help="finished monitor-market-regime-{CODE}-{YYYY-MM-DD}.md report")
    parser.add_argument("--code", help="index code or alias (inferred from --report when omitted)")
    parser.add_argument("--snapshot-json", type=Path, help="optional precomputed build_regime.py --format json file")
    parser.add_argument("--monitor-dir", type=Path, help="directory containing monitor reports (default: report parent or output/monitor)")
    # Same snapshot inputs as build_regime.py (shared definition, no second copy).
    br.add_snapshot_arguments(parser)
    parser.add_argument("--cycle-html", type=Path)
    parser.add_argument("--cycle-bear-report", type=Path)
    parser.add_argument("--valuation-report", type=Path)
    parser.add_argument("--conclusion", help="optional AI-synthesized conclusion text overriding the report section")
    parser.add_argument("--output", type=Path, help="HTML output path; the snapshot JSON is written next to it (existing files get a (1) suffix)")
    return parser


def _pin_report_inputs(args: argparse.Namespace, parsed: dict[str, Any], kwargs: dict[str, Any]) -> None:
    """Rebuild the snapshot at the finished report's own cutoffs (explicit CLI flags still win).

    Without this, re-rendering an older Markdown report after the caches moved on would draw
    the banner/charts/matrix from newer data while quoting the old report's takeaways.
    """
    inputs = parsed.get("inputs") or {}
    if args.analysis_date is None and parsed.get("analysis_date"):
        kwargs["analysis_date"] = cc.parse_date(parsed["analysis_date"])
    if args.as_of is None:
        pinned = inputs.get("as_of") or parsed.get("data_date")
        if pinned:
            kwargs["as_of"] = cc.parse_date(pinned)
    if args.latest_trading_day is None and inputs.get("latest_trading_day"):
        kwargs["latest_trading_day"] = cc.parse_date(inputs["latest_trading_day"])
    if args.as_of is None and inputs.get("nhnl_as_of"):
        kwargs["nhnl_as_of"] = cc.parse_date(inputs["nhnl_as_of"])
    if kwargs["week_in_progress"] is None and isinstance(inputs.get("week_in_progress"), bool):
        kwargs["week_in_progress"] = inputs["week_in_progress"]


def run(argv: list[str] | None = None) -> Path:
    args = build_parser().parse_args(argv)
    if not (args.report or args.code or args.snapshot_json):
        raise ValueError("必须提供 --report、--code 或 --snapshot-json 之一。")

    parsed_report: dict[str, Any] | None = None
    if args.report is not None:
        if not args.report.is_file():
            raise FileNotFoundError(f"找不到周期判断报告：{args.report}")
        parsed_report = parse_regime_report(args.report)

    monitor_dir = args.monitor_dir or (args.report.parent if args.report is not None else br.DEFAULT_MONITOR_DIR)

    if args.snapshot_json is not None:
        snap = load_snapshot_json(args.snapshot_json)
    else:
        code = args.code or (parsed_report["code"] if parsed_report else None)
        if not code:
            raise ValueError("无法从 --report 推断指数代码，请显式传入 --code。")
        kwargs = br.snapshot_kwargs(args, monitor_dir)
        if parsed_report is not None:
            _pin_report_inputs(args, parsed_report, kwargs)
        snap = br.build_snapshot(code, **kwargs)

    # Only quote the Markdown takeaways & AI conclusion when they describe the same data cutoff as the snapshot.
    takeaways: list[tuple[str, str]] | None = None
    conclusion: list[str] | None = None
    authored = False
    if args.conclusion:
        conclusion = [ln for ln in args.conclusion.splitlines() if ln.strip()]
        authored = br.is_authored_conclusion(conclusion, snap)
    if parsed_report:
        report_date = parsed_report.get("data_date")
        same_cutoff = report_date in (None, snap["cycle"]["data_date"])
        if parsed_report["takeaways"]:
            if same_cutoff:
                takeaways = parsed_report["takeaways"]
            else:
                print(
                    f"warning: {args.report.name} 行情数据截至 {report_date}，与本次快照 {snap['cycle']['data_date']} 不一致；"
                    "白话速读改用快照重新生成。",
                    file=sys.stderr,
                )
        if conclusion is None and parsed_report.get("conclusion") and same_cutoff:
            conclusion = parsed_report["conclusion"]
            authored = br.is_authored_conclusion(conclusion, snap, parsed_report["text"])

    default_out = (
        args.report.with_suffix(".html")
        if args.report is not None
        else monitor_dir / f"monitor-market-regime-{snap['index']['code']}-{snap['analysis_date']}.html"
    )
    out_path, snapshot_path = unique_pair(args.output or default_out)

    chart_series = load_chart_series(
        snap,
        cache_root=args.cache_root,
        cycles_json=args.cycles_json,
        close_file=args.close_file,
        nhnl_csv=args.nhnl_csv,
        valuation_file=args.valuation_file,
    )
    links = discover_links(
        snap,
        monitor_dir=monitor_dir,
        regime_md=args.report,
        cycle_html=args.cycle_html,
        cycle_bull_report=args.cycle_bull_report,
        cycle_bear_report=args.cycle_bear_report,
        nhnl_report=args.nhnl_report,
        valuation_report=args.valuation_report,
    )
    html_text = render_page(
        snap,
        chart_series=chart_series,
        links=links,
        out_path=out_path,
        takeaways=takeaways,
        conclusion=conclusion,
    )
    payload = br.snapshot_payload(snap, conclusion, authored=authored)
    snapshot_text = dump_snapshot(payload, history_payload(snap, chart_series))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_text, encoding="utf-8")
    snapshot_path.write_text(snapshot_text, encoding="utf-8")
    return out_path


def main(argv: list[str] | None = None) -> int:
    try:
        out_path = run(argv)
    except (br.ScopeError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(str(out_path))
    print(str(out_path.with_suffix(".json")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

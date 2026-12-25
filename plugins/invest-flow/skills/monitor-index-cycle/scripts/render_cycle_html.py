#!/usr/bin/env python3
"""Render one concise, chart-backed HTML page per index from its bull and bear
cycle reports.

Reads the finished bull and bear Markdown reports (the table between the
cycle-table markers, the bold 结论 line, the optional 一分钟白话速读 section,
the 当前位置 line and the bear report's 作废的反弹 appendix) and writes one
self-contained page, monitor-index-cycle-{CODE}-{YYYY-MM-DD}.html, next to them: status,
position gauge, a full-history bull/bear chart, an optional rolling P/E
percentile chart (with --pe-file; finished peaks/troughs marked), a one-minute
summary (the report's takeaways plus computed 天数 vs median and PE TTM vs
median lines),
per-cycle charts for bull then bear, and links back to both Markdown files.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import statistics
import sys
import warnings
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

SCRIPTS_DIR = Path(__file__).resolve().parent
SHARED_DIR = SCRIPTS_DIR.parents[1] / "market-data-router" / "scripts"
for _path in (SCRIPTS_DIR, SHARED_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from calculate_cycles import STATE_LINE_NOTE  # noqa: E402
from report_wording import require_clean  # noqa: E402

TABLE_RE = re.compile(r"<!--\s*cycle-table:start\s*-->(.*?)<!--\s*cycle-table:end\s*-->", re.S)
CONFIRM_RE = re.compile(r"(熊市|牛市)确认线[为是]?\s*\*\*([\d,]+(?:\.\d+)?)\*\*")
REF_RE = re.compile(r"\s*\[[A-Z]+\d+\]")
POSITION_RE = re.compile(r"^>\s*\*\*当前位置[：:](.+?)\*\*\s*$", re.M)
NUM = r"[\d,]+(?:\.\d+)?"
THRESHOLD = 0.20
DEFAULT_GUARD_DAYS = 180
DEFAULT_PERCENTILE_YEARS = 10
KIND_TEXT = {"bull": "牛市", "bear": "熊市"}


# ---------------------------------------------------------------- parsing

def _sections(text: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return sections


def _clean(cell: str) -> str:
    return cell.replace("**", "").strip().rstrip("*").strip()


def _number(cell: str) -> float | None:
    raw = _clean(cell).replace(",", "").replace("%", "").replace("−", "-").replace("+", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _split_headline(item: str) -> tuple[str, str]:
    match = re.match(r"^\*\*(.+?)\*\*[：:]?\s*(.*)$", item)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    head, sep, rest = item.partition("。")
    return head + sep, rest.strip()


def _takeaway(item: str) -> tuple[str, str]:
    """Headline + detail; a short bold label absorbs the first sentence."""
    head, detail = _split_headline(item)
    if len(head) <= 6 and not head.endswith(("。", "！", "？")) and detail:
        first = detail.partition("。")
        first_text = first[0] + first[1]
        head, detail = f"{head}：{first_text}", detail[len(first_text):].strip()
    return head, detail


def parse_table(block: str, kind: str) -> tuple[list[dict], dict | None]:
    """Cycle rows (completed + current) and the 历史均值 row from the marked table."""
    lines = [ln.strip() for ln in block.splitlines() if ln.strip().startswith("|")]
    if len(lines) < 2:
        raise ValueError("周期表为空")
    header = [_clean(c) for c in lines[0].strip("|").split("|")]

    def col(*names: str) -> int | None:
        for i, h in enumerate(header):
            if any(name in h for name in names):
                return i
        return None

    idx = {"seq": col("序号"), "start": col("起始日"), "end": col("终止日"),
           "days": col("持续天数"), "amp": col("幅度"), "cause": col("主要原因", "原因")}
    missing = [k for k, v in idx.items() if v is None and k != "cause"]
    if missing:
        raise ValueError(f"周期表缺少列：{missing}（表头：{header}）")

    cycles, mean = [], None
    for line in lines[2:]:
        cells = [c for c in line.strip("|").split("|")]
        if len(cells) < len(header):
            continue
        seq = _clean(cells[idx["seq"]])
        days, amp = _number(cells[idx["days"]]), _number(cells[idx["amp"]])
        if amp is not None and kind == "bear" and amp > 0:
            amp = -amp                       # legacy tables wrote bear drops unsigned
        if "均值" in seq:
            mean = {"days": days, "amp": amp, "note": _clean(cells[idx["cause"]]) if idx["cause"] is not None else ""}
            continue
        if days is None or amp is None:
            continue
        cause = _clean(cells[idx["cause"]]) if idx["cause"] is not None else ""
        cycles.append({
            "seq": seq,
            "start": _clean(cells[idx["start"]]),
            "end": _clean(cells[idx["end"]]),
            "days": days,
            "amp": amp,
            "cause": REF_RE.sub("", cause).strip(),
            "current": any(k in seq for k in ("本轮", "至今", "进行中")),
        })
    if not cycles:
        raise ValueError("周期表里没有可解析的周期行")
    return cycles, mean


def parse_position(text: str) -> dict | None:
    """Parse the optional `> **当前位置：最新收盘 X（YYYY-MM-DD），较本轮最高收盘 E（YYYY-MM-DD）−Y%；
    熊市确认线 Z，还需下跌 W%。**` line (the extreme price/date are optional).
    Returns None when absent or incomplete."""
    line = POSITION_RE.search(text)
    if not line:
        return None
    body = line.group(1)
    close = re.search(rf"最新收盘\s*({NUM})\s*[（(](\d{{4}}-\d{{2}}-\d{{2}})[)）]", body)
    offset = re.search(rf"较本轮(最高|最低)收盘\s*(?:({NUM})\s*(?:[（(](\d{{4}}-\d{{2}}-\d{{2}})[)）])?\s*)?"
                       r"([+\-−]?\d+(?:\.\d+)?)%", body)
    confirm = re.search(rf"(熊市|牛市)确认线\s*({NUM})", body)
    need = re.search(r"还需(下跌|上涨)\s*(\d+(?:\.\d+)?)%", body)
    if not (close and offset and confirm):
        warnings.warn("当前位置行格式不完整，已跳过位置条渲染", stacklevel=2)
        return None
    void = re.search(rf"作废线\s*({NUM})", body)
    settle = re.search(rf"(?:转牛线|坐实线)\s*({NUM})", body)
    settle_date = re.search(r"(?:转牛观察日|坐实日)\s*(\d{4}-\d{2}-\d{2})", body)
    pending = None
    if void and settle:
        pending = {
            "void": float(void.group(1).replace(",", "")),
            "void_text": void.group(1),
            "settle": float(settle.group(1).replace(",", "")),
            "settle_text": settle.group(1),
            "settle_date": settle_date.group(1) if settle_date else "",
        }
    return {
        "pending": pending,
        "close": float(close.group(1).replace(",", "")),
        "close_text": close.group(1),
        "date": close.group(2),
        "extreme_kind": offset.group(1),
        "extreme": float(offset.group(2).replace(",", "")) if offset.group(2) else None,
        "extreme_text": offset.group(2) or "",
        "extreme_date": offset.group(3) or "",
        "offset": float(offset.group(4).replace("−", "-")),
        "confirm_kind": confirm.group(1),
        "confirm": float(confirm.group(2).replace(",", "")),
        "confirm_text": confirm.group(2),
        "need_dir": need.group(1) if need else "",
        "need": float(need.group(2)) if need else None,
    }


def parse_report(text: str, kind: str | None = None,
                 allow_missing_table: bool = False,
                 parse_structured: bool = True) -> dict:
    title_match = re.search(r"^# (.+)$", text, re.M)
    title = title_match.group(1).strip() if title_match else "指数牛熊周期"
    if kind is None:
        kind = "bear" if "熊市" in title else "bull"
    name = re.sub(r"历史(牛市|熊市)周期.*$", "", title).strip() or title

    meta = {}
    for key, pattern in (("analysis_date", r"分析日期[：:]\s*(\d{4}-\d{2}-\d{2})"),
                         ("data_date", r"数据截至[：:]?\s*(\d{4}-\d{2}-\d{2})")):
        found = re.search(pattern, text)
        meta[key] = found.group(1) if found else ""

    table = TABLE_RE.search(text)
    if table:
        cycles, mean = parse_table(table.group(1), kind)
        completed = [c for c in cycles if not c["current"]]
        if mean is None and completed:
            mean = {"days": sum(c["days"] for c in completed) / len(completed),
                    "amp": sum(c["amp"] for c in completed) / len(completed), "note": ""}
    elif allow_missing_table:
        cycles, mean = [], None
    else:
        raise ValueError("报告缺少 <!-- cycle-table:start --> … <!-- cycle-table:end --> 周期表")

    conclusion = re.search(r"^>\s*\*\*结论[：:](.+?)\*\*\s*(.*)$", text, re.M)
    takeaways: list[tuple[str, str]] = []
    plain = next((lines for heading, lines in _sections(text).items() if "白话速读" in heading), None)
    if plain:
        for line in plain:
            match = re.match(r"^(?:\d+\.|[-*])\s+(.*)$", line)
            if match:
                takeaways.append(_takeaway(match.group(1).strip()))
    if not takeaways and conclusion:
        # No plain-language section: the verdict box shows the bold conclusion,
        # so list the supporting sentences as the takeaways.
        sentences = [s + "。" for s in re.split(r"。", conclusion.group(2)) if s.strip()]
        takeaways = [(s.strip(), "") for s in sentences] or [(conclusion.group(1).strip(), "")]
    if not takeaways:
        raise ValueError("报告缺少『一分钟白话速读』小节或顶部 `> **结论：…**` 结论行")

    confirm = CONFIRM_RE.search(text) if parse_structured else None
    return {
        "position": parse_position(text) if parse_structured else None,
        "title": title,
        "name": name,
        "kind": kind,
        **meta,
        "headline": conclusion.group(1).strip() if conclusion else takeaways[0][0],
        "takeaways": takeaways,
        "cycles": cycles,
        "mean": mean,
        "confirm": {"kind": confirm.group(1), "level": confirm.group(2)} if confirm else None,
        "voided": parse_voided(text) if parse_structured else [],
    }


# ---------------------------------------------------------------- structured json

def _fmt_level(value: float) -> str:
    return f"{value:,.2f}"


def position_from_current(current: dict | None) -> dict | None:
    """Build position-gauge data directly from calculate_cycles.py JSON `current`."""
    if not current:
        return None
    is_bull = current["kind"] == "bull"
    close = float(current["latest_close"])
    extreme = float(current["extreme_close"])
    confirm = float(current["reverse_line"])
    pending = None
    if (current.get("stage") == "pending"
            and current.get("void_line") is not None
            and current.get("settle_line") is not None):
        void_val = float(current["void_line"])
        settle_val = float(current["settle_line"])
        pending = {
            "void": void_val,
            "void_text": _fmt_level(void_val),
            "settle": settle_val,
            "settle_text": _fmt_level(settle_val),
            "settle_date": current.get("settle_date") or "",
        }
    return {
        "pending": pending,
        "close": close,
        "close_text": _fmt_level(close),
        "date": current["latest_date"],
        "extreme_kind": "最高" if is_bull else "最低",
        "extreme": extreme,
        "extreme_text": _fmt_level(extreme),
        "extreme_date": current["extreme_date"],
        "offset": (close / extreme - 1.0) * 100.0 if extreme else 0.0,
        "confirm_kind": "熊市" if is_bull else "牛市",
        "confirm": confirm,
        "confirm_text": _fmt_level(confirm),
        "need_dir": "下跌" if is_bull else "上涨",
        "need": abs((confirm / close - 1.0) * 100.0) if close else None,
    }


def confirm_from_current(current: dict | None) -> dict | None:
    if not current:
        return None
    return {
        "kind": "熊市" if current["kind"] == "bull" else "牛市",
        "level": _fmt_level(float(current["reverse_line"])),
    }


def voided_from_json(items: list[dict] | None) -> list[dict]:
    return [
        {
            "start": r["start_date"],
            "end": r["peak_date"],
            "days": float(r["duration_days"]),
            "amp": float(r["return_pct"]),
            "void": r["void_date"],
            "peak_close": float(r["peak_close"]) if r.get("peak_close") is not None else None,
        }
        for r in (items or [])
    ]


def cycles_from_json(items: list[dict] | None, kind: str) -> tuple[list[dict], dict | None]:
    rows = []
    for idx, c in enumerate(items or [], start=1):
        if c.get("kind") != kind:
            continue
        is_current = c.get("status") == "ongoing"
        rows.append({
            "seq": f"({idx}，本轮至今)" if is_current else f"({idx})",
            "start": c["start_date"],
            "end": c["end_date"],
            "days": float(c["duration_days"]),
            "amp": float(c["return_pct"]),
            "cause": "",
            "current": is_current,
            "start_close": float(c["start_close"]) if c.get("start_close") is not None else None,
            "end_close": float(c["end_close"]) if c.get("end_close") is not None else None,
        })
    completed = [c for c in rows if not c["current"]]
    mean = (
        {
            "days": sum(c["days"] for c in completed) / len(completed),
            "amp": sum(c["amp"] for c in completed) / len(completed),
            "note": "",
        }
        if completed else None
    )
    return rows, mean


def apply_cycles_data(bull: dict | None, bear: dict | None,
                      data: dict) -> tuple[dict | None, dict | None]:
    """Merge structured calculate_cycles.py JSON into parsed Markdown reports.

    JSON is authoritative for position, pending/confirm lines, voided rallies,
    exact turning-point closes and data_date; Markdown keeps human-authored
    narrative (title, headline, takeaways, curated table seq & causes). When a
    Markdown report omits the table (or only one side report exists), cycles
    are filled directly from JSON.
    """
    if not isinstance(data, dict) or not isinstance(data.get("cycles"), list):
        raise ValueError("cycles JSON 缺少 cycles 列表")
    base = bull or bear
    if base is None:
        raise ValueError("至少需要一份牛市或熊市报告")

    current = data.get("current")
    position = position_from_current(current)
    confirm = confirm_from_current(current)
    voided = voided_from_json(data.get("voided_rallies"))
    latest_date = current.get("latest_date") if isinstance(current, dict) else ""

    exact_closes = {
        (c["kind"], c["start_date"], c["end_date"]): (float(c["start_close"]), float(c["end_close"]))
        for c in data["cycles"]
        if c.get("start_close") is not None and c.get("end_close") is not None
    }
    by_start = {
        (c["kind"], c["start_date"]): (float(c["start_close"]), float(c["end_close"]))
        for c in data["cycles"]
        if c.get("start_close") is not None and c.get("end_close") is not None
    }

    out: dict[str, dict | None] = {"bull": bull, "bear": bear}
    for kind in ("bull", "bear"):
        report = out[kind]
        json_cycles, json_mean = cycles_from_json(data["cycles"], kind)
        if report is None:
            if not json_cycles:
                continue
            report = {
                "position": position,
                "title": f'{base["name"]}历史{KIND_TEXT[kind]}周期',
                "name": base["name"],
                "kind": kind,
                "analysis_date": base.get("analysis_date", ""),
                "data_date": latest_date or base.get("data_date", ""),
                "headline": base["headline"],
                "takeaways": list(base["takeaways"]),
                "cycles": json_cycles,
                "mean": json_mean,
                "confirm": confirm,
                "voided": voided if kind == "bear" else [],
            }
            out[kind] = report
            continue

        report = dict(report)
        if not report["cycles"]:
            report["cycles"] = json_cycles
            report["mean"] = json_mean
        else:
            enriched = []
            for c in report["cycles"]:
                row = dict(c)
                pair = exact_closes.get((kind, row["start"], row["end"])) or by_start.get((kind, row["start"]))
                if pair:
                    row["start_close"], row["end_close"] = pair
                enriched.append(row)
            report["cycles"] = enriched
        if position is not None:
            report["position"] = position
        if confirm is not None:
            report["confirm"] = confirm
        if latest_date:
            report["data_date"] = latest_date
        if kind == "bear":
            report["voided"] = voided
        out[kind] = report
    return out["bull"], out["bear"]


# ---------------------------------------------------------------- rendering

def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def inline_md(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc(REF_RE.sub("", text)))


def pct(value: float) -> str:
    return f"{value:+.1f}%".replace("-", "−")


def days_text(value: float) -> str:
    return f"{value:,.0f} 天"


def icon(name: str, size: int = 18) -> str:
    paths = {
        "trend-down": '<polyline points="3,6 9,12 13,8 21,16"/><polyline points="15,16 21,16 21,10"/>',
        "trend-up": '<polyline points="3,18 9,12 13,16 21,8"/><polyline points="15,8 21,8 21,14"/>',
        "pause": '<circle cx="12" cy="12" r="9"/><line x1="10" y1="9" x2="10" y2="15"/><line x1="14" y1="9" x2="14" y2="15"/>',
        "doc": '<path d="M6 3 H14 L19 8 V21 H6 Z"/><polyline points="14,3 14,8 19,8"/><line x1="9" y1="13" x2="16" y2="13"/><line x1="9" y1="17" x2="16" y2="17"/>',
        "swap": '<polyline points="16,3 20,7 16,11"/><line x1="4" y1="7" x2="20" y2="7"/><polyline points="8,21 4,17 8,13"/><line x1="20" y1="17" x2="4" y2="17"/>',
        "clock": '<circle cx="12" cy="12" r="9"/><polyline points="12,7 12,12 15,14"/>',
        "ruler": '<path d="M3 17 L17 3 L21 7 L7 21 Z"/><line x1="7" y1="13" x2="9" y2="15"/><line x1="10" y1="10" x2="12" y2="12"/><line x1="13" y1="7" x2="15" y2="9"/>',
        "flag": '<line x1="5" y1="21" x2="5" y2="4"/><path d="M5 4 H18 L15 8.5 L18 13 H5"/>',
    }
    return (f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
            f'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
            f'aria-hidden="true">{paths[name]}</svg>')


def nice_ticks(lo: float, hi: float, count: int = 4) -> list[float]:
    import math
    raw = (hi - lo) / max(count, 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    ticks, v = [], math.floor(lo / step) * step
    while v <= hi + step * 1e-9:
        ticks.append(round(v, 10))
        v += step
    if ticks[-1] < hi:
        ticks.append(round(v, 10))
    return ticks


def bar_chart(key: str, caption: str, cycles: list[dict], mean: float | None,
              kind: str, fmt, group: str | None = None) -> str:
    group = group or kind
    values = [c[key] for c in cycles]
    w, h, left, right, top, bottom = 720, 210, 56, 16, 16, 30
    n = len(values)
    step = (w - left - right) / n
    span = values + ([mean] if mean is not None else []) + [0.0]
    ticks = nice_ticks(min(span), max(span))
    lo, hi = ticks[0], ticks[-1]

    def y(v: float) -> float:
        return top + (hi - v) / (hi - lo) * (h - top - bottom)

    grid = "".join(
        f'<line class="grid" x1="{left}" x2="{w - right}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
        f'<text class="tick" x="{left - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{fmt(t)}</text>'
        for t in ticks)
    bars, labels, hits = [], [], []
    bar_w = max(min(step * 0.62, 28), 2)
    label_every = max(1, round(n / 10))
    # Highlight the running cycle; with none running, the latest completed one.
    focus = next((i for i, c in enumerate(cycles) if c["current"]), n - 1)
    focus_label = "本轮" if cycles[focus]["current"] else "上一轮"
    for i, (c, v) in enumerate(zip(cycles, values)):
        x = left + step * (i + 0.5)
        y0, y1 = sorted((y(0.0), y(v)))
        cls = f"bar {kind}" + (" current" if i == focus else "")
        bars.append(f'<rect class="{cls}" data-g="{group}" data-i="{i}" x="{x - bar_w / 2:.1f}" y="{y0:.1f}" '
                    f'width="{bar_w:.1f}" height="{max(y1 - y0, 0.8):.1f}" rx="2"/>')
        if i == focus:
            ty = y1 + 13 if v < 0 else y0 - 5
            bars.append(f'<text class="annot strong" x="{x:.1f}" y="{ty:.1f}" text-anchor="middle">{focus_label}</text>')
        if i % label_every == 0 or i == focus:
            labels.append(f'<text class="tick" x="{x:.1f}" y="{h - 8}" text-anchor="middle">{esc(c["start"][:4])}</text>')
        hits.append(f'<rect class="hit" data-g="{group}" data-i="{i}" x="{x - step / 2:.1f}" y="{top}" '
                    f'width="{step:.1f}" height="{h - top - bottom}"/>')
    mean_line = ""
    if mean is not None:
        mean_line = (f'<line class="threshold" x1="{left}" x2="{w - right}" y1="{y(mean):.1f}" y2="{y(mean):.1f}"/>'
                     f'<text class="annot" x="{left + 4}" y="{y(mean) - 5:.1f}" text-anchor="start">'
                     f'历史均值 {fmt(mean)}</text>')
    return (f'<figure class="chart"><figcaption>{esc(caption)}</figcaption>'
            f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="{esc(caption)}柱状图，虚线为历史均值">'
            f'{grid}<line class="axis" x1="{left}" x2="{w - right}" y1="{y(0.0):.1f}" y2="{y(0.0):.1f}"/>'
            f'{"".join(bars)}{mean_line}{"".join(labels)}{"".join(hits)}</svg></figure>')


def pending_position_block(pos: dict) -> str:
    """Pending bull: where the latest close sits between the void and settle lines."""
    pend = pos["pending"]
    lo, hi = pend["void"], pend["settle"]
    w, left, right, track_y = 720, 14, 14, 34

    def x(v: float) -> float:
        frac = min(max((v - lo) / (hi - lo), 0.0), 1.0) if hi > lo else 0.5
        return left + frac * (w - left - right)

    vx, sx, lx = x(lo), x(hi), x(pos["close"])
    latest_anchor = "end" if lx > w * 0.85 else "start" if lx < w * 0.15 else "middle"
    settle_label = f'转牛线 {pend["settle_text"]}'
    svg = (f'<svg viewBox="0 0 {w} 64" role="img" aria-label="最新收盘在作废线与转牛线之间的位置">'
           f'<line class="track" x1="{left}" x2="{w - right}" y1="{track_y}" y2="{track_y}"/>'
           f'<line class="span" x1="{vx:.1f}" x2="{lx:.1f}" y1="{track_y}" y2="{track_y}"/>'
           f'<line class="confirm-mark bear" x1="{vx:.1f}" x2="{vx:.1f}" y1="{track_y - 10}" y2="{track_y + 10}"/>'
           f'<line class="confirm-mark bull" x1="{sx:.1f}" x2="{sx:.1f}" y1="{track_y - 10}" y2="{track_y + 10}"/>'
           f'<circle class="latest" cx="{lx:.1f}" cy="{track_y}" r="6"/>'
           f'<text class="annot strong" x="{lx:.1f}" y="{track_y - 13}" text-anchor="{latest_anchor}">'
           f'最新 {esc(pos["close_text"])}</text>'
           f'<text class="tick confirm-text" x="{vx:.1f}" y="{track_y + 24}" text-anchor="start">'
           f'作废线 {esc(pend["void_text"])}</text>'
           f'<text class="tick" x="{sx:.1f}" y="{track_y + 24}" text-anchor="end">{esc(settle_label)}</text></svg>')
    to_void = (pend["void"] / pos["close"] - 1) * 100
    to_settle = (pend["settle"] / pos["close"] - 1) * 100
    settle_date = f' · 转牛观察日 <b>{esc(pend["settle_date"])}</b>' if pend["settle_date"] else ""
    sub = (f'{esc(pos["date"])} 收盘 · 距作废线 <b>{pct(to_void)}</b> · 距转牛线 <b>{pct(to_settle)}</b>'
           f'{settle_date} · {pos["confirm_kind"]}确认线 {esc(pos["confirm_text"])}')
    return (f'<div class="position pending"><div class="pos-head">{icon("flag")}'
            f'<span class="pos-label">当前位置 · 反弹观察</span>'
            f'<span class="pos-value">{esc(pos["close_text"])}</span>'
            f'<span class="pos-sub">{sub}</span></div>{svg}'
            f'<p class="pos-note">收盘跌破作废线：反弹结束，上一轮熊市延续；'
            f'收盘超过转牛线，或转牛观察日后再创本轮新高：确认升级为新牛市。{STATE_LINE_NOTE}</p></div>')


def position_block(pos: dict | None, threshold: float = THRESHOLD) -> str:
    """Where the latest close sits between the running extreme and the confirm line."""
    if not pos:
        return ""
    if pos.get("pending"):
        return pending_position_block(pos)
    bear_line = pos["confirm_kind"] == "熊市"
    decimals = len(pos["close_text"].split(".")[1]) if "." in pos["close_text"] else 0
    fmt = lambda v: f"{v:,.{decimals}f}"
    if pos["extreme"] is not None:
        extreme, extreme_text = pos["extreme"], pos["extreme_text"]
    else:
        # Fall back to undoing the reversal threshold on the confirm line; this
        # can be off by one in the last digit because the line itself is rounded.
        extreme = pos["confirm"] / (1 - threshold) if bear_line else pos["confirm"] / (1 + threshold)
        extreme_text = fmt(extreme)
    lo, hi = sorted((pos["confirm"], extreme))
    w, left, right, track_y = 720, 14, 14, 34

    def x(v: float) -> float:
        frac = min(max((v - lo) / (hi - lo), 0.0), 1.0) if hi > lo else 1.0
        return left + frac * (w - left - right)

    cx, ex, lx = x(pos["confirm"]), x(extreme), x(pos["close"])
    line_cls = "bear" if bear_line else "bull"
    extreme_label = f'本轮{pos["extreme_kind"]}收盘 {extreme_text}' + (
        f'（{pos["extreme_date"]}）' if pos["extreme_date"] else "")
    confirm_label = f'{pos["confirm_kind"]}确认线 {pos["confirm_text"]}'

    def end_label(xv: float, label: str, cls: str) -> str:
        anchor = "start" if xv < w / 2 else "end"
        return f'<text class="tick {cls}" x="{xv:.1f}" y="{track_y + 24}" text-anchor="{anchor}">{esc(label)}</text>'

    latest_anchor = "end" if lx > w * 0.85 else "start" if lx < w * 0.15 else "middle"
    svg = (f'<svg viewBox="0 0 {w} 64" role="img" aria-label="最新收盘在确认线与本轮极值之间的位置">'
           f'<line class="track" x1="{left}" x2="{w - right}" y1="{track_y}" y2="{track_y}"/>'
           f'<line class="span" x1="{min(lx, ex):.1f}" x2="{max(lx, ex):.1f}" y1="{track_y}" y2="{track_y}"/>'
           f'<line class="confirm-mark {line_cls}" x1="{cx:.1f}" x2="{cx:.1f}" y1="{track_y - 10}" y2="{track_y + 10}"/>'
           f'<line class="extreme-mark" x1="{ex:.1f}" x2="{ex:.1f}" y1="{track_y - 8}" y2="{track_y + 8}"/>'
           f'<circle class="latest" cx="{lx:.1f}" cy="{track_y}" r="6"/>'
           f'<text class="annot strong" x="{lx:.1f}" y="{track_y - 13}" text-anchor="{latest_anchor}">'
           f'最新 {esc(pos["close_text"])}</text>'
           f'{end_label(cx, confirm_label, "confirm-text")}{end_label(ex, extreme_label, "")}</svg>')
    need = (f' · 距{pos["confirm_kind"]}确认线还需{pos["need_dir"]} <b>{pos["need"]:.2f}%</b>'
            if pos["need"] is not None else "")
    offset = f'{pos["offset"]:+.2f}%'.replace("-", "−")
    return (f'<div class="position"><div class="pos-head">{icon("flag")}<span class="pos-label">当前位置</span>'
            f'<span class="pos-value">{esc(pos["close_text"])}</span>'
            f'<span class="pos-sub">{esc(pos["date"])} 收盘 · 较本轮{pos["extreme_kind"]}收盘 <b>{offset}</b>{need}</span></div>'
            f'{svg}<p class="pos-note">{STATE_LINE_NOTE}</p></div>')


def tile(label: str, value: str, sub: str = "", extra_cls: str = "") -> str:
    return (f'<div class="tile {extra_cls}"><div class="tile-label">{label}</div>'
            f'<div class="tile-value">{value}</div><div class="tile-sub">{sub}</div></div>')


VOID_ROW_RE = re.compile(
    r"^\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*(\d{4}-\d{2}-\d{2})\s*\|\s*([\d,]+)\s*\|\s*([+\-−]?[\d.]+)%\s*\|"
    r"\s*(\d{4}-\d{2}-\d{2}|—)\s*\|\s*(\d{4}-\d{2}-\d{2})\s*\|", re.M)


def parse_voided(text: str) -> list[dict]:
    """Rows of the 作废的反弹 appendix (bear report), if present."""
    section = next((lines for heading, lines in _sections(text).items() if "作废的反弹" in heading), None)
    if not section:
        return []
    rallies = []
    for match in VOID_ROW_RE.finditer("\n".join(section)):
        rallies.append({"start": match.group(1), "end": match.group(2),
                        "days": float(match.group(3).replace(",", "")),
                        "amp": float(match.group(4).replace("−", "-")), "void": match.group(6)})
    return rallies


# ---------------------------------------------------------------- timeline

def _day(text: str) -> date:
    return date.fromisoformat(text[:10])


def build_segments(bull: dict | None, bear: dict | None) -> list[dict]:
    """Both tables' cycles in date order, each tagged with its kind."""
    segments = []
    for report in (bull, bear):
        if report:
            segments += [{**c, "kind": report["kind"]} for c in report["cycles"]]
    segments.sort(key=lambda c: (c["start"], c["end"]))
    return segments


def chain_levels(segments: list[dict], anchor: float | None) -> list[tuple[float, float]]:
    """(start, end) index level per segment, rebuilt backwards from the latest
    extreme by undoing each amplitude. Without an anchor the last extreme is 100."""
    levels: list[tuple[float, float]] = [(0.0, 0.0)] * len(segments)
    end = anchor if anchor else 100.0
    for i in range(len(segments) - 1, -1, -1):
        start = end / (1 + segments[i]["amp"] / 100)
        levels[i] = (start, end)
        end = start
    return levels


def weekly(points: list) -> list:
    """Last close of each ISO week (keeps the page small)."""
    out: dict[tuple[int, int], object] = {}
    for point in points:
        out[point.date.isocalendar()[:2]] = point
    return list(out.values())


def log_ticks(lo: float, hi: float) -> list[float]:
    import math
    for steps in ((1, 2, 5), (1, 1.5, 2, 3, 5, 7)):
        ticks = [m * 10 ** e for e in range(math.floor(math.log10(lo)), math.ceil(math.log10(hi)) + 1)
                 for m in steps if lo <= m * 10 ** e <= hi]
        if len(ticks) >= 3:
            return ticks
    return [lo, hi]


def tick_label(value: float) -> str:
    return f"{value:,.0f}" if value >= 100 else f"{value:,.1f}".rstrip("0").rstrip(".")


def timeline_chart(segments: list[dict], position: dict | None, prices: list | None,
                   voided: list[dict], pending: bool) -> tuple[str, list[dict]]:
    """Full-history chart: bull/bear bands behind the index (log scale), the
    line coloured by phase. Returns the SVG figure and voided-rally tooltip data."""
    import math
    if not segments:
        return "", []
    w, h, left, right, top, bottom = 960, 300, 58, 16, 14, 28
    first, last_end = _day(segments[0]["start"]), _day(segments[-1]["end"])
    latest_day = _day(position["date"]) if position else last_end
    x0, x1 = first.toordinal(), max(last_end, latest_day).toordinal()

    def x(d: date) -> float:
        return left + (d.toordinal() - x0) / max(x1 - x0, 1) * (w - left - right)

    # One polyline per segment; points are weekly closes when a price file is
    # given, otherwise just the chained turning points.
    if prices:
        series = [p for p in weekly(prices) if first <= p.date] 
        exact = {p.date: p.close for p in prices}
        by_seg = []
        for c in segments:
            s, e = _day(c["start"]), _day(c["end"])
            pts = [(s, exact.get(s))] + [(p.date, p.close) for p in series if s < p.date < e] + [(e, exact.get(e))]
            by_seg.append([(d, v) for d, v in pts if v])
        tail = [(_day(segments[-1]["end"]), exact.get(_day(segments[-1]["end"])))] + \
               [(p.date, p.close) for p in series if p.date > _day(segments[-1]["end"])]
        if prices[-1].date > tail[-1][0]:
            tail.append((prices[-1].date, prices[-1].close))
        source = "指数收盘（周线，取每周最后一个交易日）"
    elif all(c.get("start_close") is not None and c.get("end_close") is not None for c in segments):
        by_seg = [[(_day(c["start"]), c["start_close"]), (_day(c["end"]), c["end_close"])] for c in segments]
        tail = [(_day(segments[-1]["end"]), segments[-1]["end_close"])]
        if position and _day(position["date"]) > tail[0][0]:
            tail.append((_day(position["date"]), position["close"]))
        source = "峰谷收盘点位来自周期 JSON，未提供逐日收盘"
    else:
        anchor = position["extreme"] if position and position.get("extreme") else None
        levels = chain_levels(segments, anchor)
        by_seg = [[(_day(c["start"]), a), (_day(c["end"]), b)] for c, (a, b) in zip(segments, levels)]
        tail = [(_day(segments[-1]["end"]), levels[-1][1])]
        if position and _day(position["date"]) > tail[0][0]:
            tail.append((_day(position["date"]), position["close"]))
        source = ("峰谷点位按周期幅度由最新极值倒推（≈）" if anchor else "峰谷相对位置（末端 = 100）") + "，未提供逐日收盘"
    tail = [(d, v) for d, v in tail if v]
    values = [v for seg in by_seg for _, v in seg] + [v for _, v in tail]
    lo, hi = min(values) * 0.92, max(values) * 1.08
    lg_lo, lg_hi = math.log10(lo), math.log10(hi)

    def y(v: float) -> float:
        return top + (lg_hi - math.log10(v)) / (lg_hi - lg_lo) * (h - top - bottom)

    grid = "".join(
        f'<line class="grid" x1="{left}" x2="{w - right}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
        f'<text class="tick" x="{left - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{tick_label(t)}</text>'
        for t in log_ticks(lo, hi))
    years = x1 // 365 - x0 // 365
    step = next(s for s in (1, 2, 5, 10, 20) if years / s <= 12)
    year_ticks = "".join(
        f'<text class="tick" x="{x(date(yr, 1, 1)):.1f}" y="{h - 8}" text-anchor="middle">{yr}</text>'
        f'<line class="grid faint" x1="{x(date(yr, 1, 1)):.1f}" x2="{x(date(yr, 1, 1)):.1f}" y1="{top}" y2="{h - bottom}"/>'
        for yr in range(first.year + 1, date.fromordinal(x1).year + 1) if yr % step == 0)

    bands, lines, hits = [], [], []
    for i, (c, pts) in enumerate(zip(segments, by_seg)):
        bx0, bx1 = x(_day(c["start"])), x(_day(c["end"]))
        cls = c["kind"] + (" current" if c["current"] else "") + (" pending" if c["current"] and pending and c["kind"] == "bull" else "")
        bands.append(f'<rect class="band {cls}" data-g="seg" data-i="{i}" x="{bx0:.1f}" y="{top}" '
                     f'width="{max(bx1 - bx0, 0.8):.1f}" height="{h - top - bottom}"/>')
        path = " ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in pts)
        lines.append(f'<polyline class="pline {c["kind"]}" points="{path}"/>')
        hits.append(f'<rect class="hit" data-g="seg" data-i="{i}" x="{bx0:.1f}" y="{top}" '
                    f'width="{max(bx1 - bx0, 2):.1f}" height="{h - top - bottom}"/>')
    if len(tail) > 1:
        lines.append(f'<polyline class="pline tail" points="{" ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in tail)}"/>')

    marks, void_data = [], []
    exact_by_day = {p.date: p.close for p in prices} if prices else {}
    for r in voided:
        peak = exact_by_day.get(_day(r["end"])) if prices else r.get("peak_close")
        if not peak:
            continue
        k = len(void_data)
        void_data.append({"seq": "作废的反弹", "s": r["start"], "e": r["end"], "d": r["days"],
                          "a": r["amp"], "c": f'作废日 {r["void"]}，并入所在熊市', "cur": False})
        marks.append(f'<circle class="void-mark" cx="{x(_day(r["end"])):.1f}" cy="{y(peak):.1f}" r="3.5"/>'
                     f'<circle class="hit" data-g="void" data-i="{k}" cx="{x(_day(r["end"])):.1f}" '
                     f'cy="{y(peak):.1f}" r="8"/>')

    latest_d, latest_v = tail[-1]
    anchor_side = "end" if x(latest_d) > w * 0.8 else "start"
    label_y = y(latest_v) - 9 if y(latest_v) > 30 else y(latest_v) + 18   # keep the label inside the plot
    latest = (f'<circle class="latest" cx="{x(latest_d):.1f}" cy="{y(latest_v):.1f}" r="4.5"/>'
              f'<text class="annot strong" x="{x(latest_d) - (8 if anchor_side == "end" else -8):.1f}" '
              f'y="{label_y:.1f}" text-anchor="{anchor_side}">最新 {tick_label(latest_v)}</text>')
    legend = ('<div class="legend"><span><i class="sw bull"></i>牛市</span><span><i class="sw bear"></i>熊市</span>'
              + ('<span><i class="sw pending"></i>反弹（牛市待确认）</span>' if pending else "")
              + ('<span><i class="sw void"></i>作废的反弹（并入熊市）</span>' if void_data else "")
              + '</div>')
    svg = (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="全历史牛熊总图：指数对数坐标，蓝色为牛市、红色为熊市">'
           f'{"".join(bands)}{grid}{year_ticks}{"".join(lines)}{"".join(marks)}{latest}{"".join(hits)}</svg>')
    figure = (f'<figure class="chart timeline"><figcaption>全历史牛熊总图 · 对数坐标 · {esc(source)}</figcaption>'
              f'{legend}{svg}</figure>')
    return figure, void_data


# ---------------------------------------------------------------- page

def _status(bull: dict | None, bear: dict | None) -> tuple[str, str, str, dict | None]:
    """(css class, icon, title, report that holds the running cycle)."""
    for report in (bull, bear):
        if report and any(c["current"] for c in report["cycles"]):
            if report["kind"] == "bull":
                pending = bool(report.get("position") and report["position"].get("pending"))
                return ("bull pending", "trend-up", "反弹（牛市待确认）", report) if pending else \
                       ("bull", "trend-up", "牛市进行中", report)
            return "bear", "trend-down", "熊市进行中", report
    return "idle", "pause", "当前没有进行中的牛市或熊市", bull or bear


def _side_section(report: dict | None, kind: str, md_href: str | None) -> tuple[str, list[dict]]:
    kind_text = KIND_TEXT[kind]
    if not report:
        return f'<section class="side"><h3>历次{kind_text}</h3><p class="note">缺少{kind_text}表。</p></section>', []
    cycles, mean = report["cycles"], report["mean"]
    rows = "".join(
        f'<tr class="{"current" if c["current"] else ""}"><td>{esc(c["seq"])}</td><td>{esc(c["start"])}</td>'
        f'<td>{esc(c["end"])}</td><td>{c["days"]:,.0f}</td><td>{pct(c["amp"])}</td>'
        f'<td class="cause">{esc(c["cause"])}</td></tr>' for c in reversed(cycles))
    completed = [c for c in cycles if not c["current"]]
    mean_text = (f'均值（{len(completed)} 轮已完成）{pct(mean["amp"])} · {days_text(mean["days"])}' if mean else "")
    link = f' · <a href="{md_href}">完整{kind_text}报告</a>' if md_href else ""
    data = [{"seq": c["seq"], "s": c["start"], "e": c["end"], "d": c["days"], "a": c["amp"],
             "c": c["cause"], "cur": c["current"]} for c in cycles]
    html_ = f"""<section class="side {kind}">
    <h3>历次{kind_text} <span class="h-sub">{mean_text}{link}</span></h3>
    <div class="pair">
    {bar_chart("amp", f"每轮{kind_text}幅度（收盘价）", cycles, mean["amp"] if mean else None, kind,
               lambda v: f"{v:+.0f}%".replace("-", "−"), kind)}
    {bar_chart("days", f"每轮{kind_text}持续天数（自然日）", cycles, mean["days"] if mean else None, kind,
               lambda v: f"{v:,.0f}", kind)}
    </div>
    <details class="table-view"><summary>全部 {len(cycles)} 轮{kind_text}明细（新→旧）</summary>
      <table><thead><tr><th>序号</th><th>起始日</th><th>终止日</th><th>天数</th><th>幅度</th><th>主要原因</th></tr></thead>
      <tbody>{rows}</tbody></table></details>
  </section>"""
    return html_, data


# ---------------------------------------------------------------- computed takeaways

COMPUTED_PREFIXES = ("天数", "估值")


def days_takeaway(lead: dict | None, other: dict | None, pending: bool) -> tuple[str, str] | None:
    """Running cycle's length against the median of completed cycles of the same kind."""
    current = next((c for c in lead["cycles"] if c["current"]), None) if lead else None
    completed = [c for c in lead["cycles"] if not c["current"]] if lead else []
    if not current or not completed:
        return None
    kind_text = KIND_TEXT[lead["kind"]]
    run_label = "反弹" if pending and lead["kind"] == "bull" else kind_text
    days = [c["days"] for c in completed]
    med_days = statistics.median(days)
    # Elapsed = start → data date; the table's own count stops at the tentative extreme.
    elapsed = current["days"]
    if lead.get("data_date"):
        elapsed = max(elapsed, (_day(lead["data_date"]) - _day(current["start"])).days)
    ratio = elapsed / med_days if med_days else 0.0
    if pending and lead["kind"] == "bull":
        if ratio < 1:
            head = (f'天数：本轮{run_label}已走 {days_text(elapsed)}，对照{kind_text}历史中位数 '
                    f'{days_text(med_days)}，{"只" if ratio < 0.5 else ""}走到约 {ratio * 100:.0f}%。')
        else:
            head = (f'天数：本轮{run_label}已走 {days_text(elapsed)}，超过{kind_text}历史中位数 '
                    f'{days_text(med_days)}（约 {ratio:.1f} 倍）。')
    elif ratio < 1:
        head = (f'天数：本轮{kind_text}已走 {days_text(elapsed)}，历史中位数 {days_text(med_days)}，'
                f'{"只" if ratio < 0.5 else ""}走到约 {ratio * 100:.0f}%。')
    else:
        head = (f'天数：本轮{kind_text}已走 {days_text(elapsed)}，超过历史中位数 '
                f'{days_text(med_days)}（约 {ratio:.1f} 倍）。')
    detail = ""
    if elapsed != current["days"]:
        detail = (f'从 {current["start"]} 起算到数据日；到暂定极值日 {current["end"]} 为 '
                  f'{days_text(current["days"])}（周期表口径）。')
    detail += (f'{len(completed)} 轮已完成{kind_text}：天数中位数 {days_text(med_days)}、均值 '
              f'{days_text(sum(days) / len(days))}，最短 {days_text(min(days))}、最长 {days_text(max(days))}；'
              f'幅度中位数 {pct(statistics.median(c["amp"] for c in completed))}，本轮（至暂定极值）{pct(current["amp"])}。')
    other_done = [c for c in other["cycles"] if not c["current"]] if other else []
    if other_done:
        detail += (f'对照：{KIND_TEXT[other["kind"]]}中位数 {days_text(statistics.median(c["days"] for c in other_done))}、'
                   f'{pct(statistics.median(c["amp"] for c in other_done))}。')
    if pending:
        detail += "当前仅按反弹计，尚未确认新牛市：若收盘跌破作废线，这段天数并回上一轮熊市。"
    return head, detail


PE_MISSING = ("估值：没有同源 PE TTM 序列，给不出历史中位数位置。",
              "生成页面时用 --pe-file 传入同一指数、同一口径的 PE TTM 序列（date,pe）即可补上这一条。")


def _shared_valuation():
    """Import the shared index valuation module (market-data-router)."""
    shared = Path(__file__).resolve().parents[2] / "market-data-router" / "scripts"
    if str(shared) not in sys.path:
        sys.path.insert(0, str(shared))
    import index_valuation
    return index_valuation


def pe_takeaway(pe: list | None, as_of: str, source: str | None,
                percentile_years: int = DEFAULT_PERCENTILE_YEARS) -> tuple[str, str] | None:
    """Latest P/E TTM against the trailing ``percentile_years`` median/percentile
    (``percentile_years=0`` uses the full series). Window and rank come from the
    shared definition in market-data-router/scripts/index_valuation.py, so the
    percentile equals monitor-index-valuation's for the same series and window."""
    iv = _shared_valuation()
    cutoff = _day(as_of) if as_of else None
    all_points = sorted(
        ((d, v) for d, v in (pe or []) if cutoff is None or d <= cutoff),
        key=lambda item: item[0],
    )
    if not all_points:
        return None
    obs_day, latest = all_points[-1]
    series = iv.Series([d for d, _ in all_points], [v for _, v in all_points])
    ranked = iv.windowed_percentile(latest, series, obs_day, percentile_years)
    if ranked is None:
        return None
    dates, values = iv.window_values(series, obs_day, percentile_years)
    points = list(zip(dates, values))
    q1, med, q3 = statistics.quantiles(values, n=4)
    rank = ranked.percentile
    start = points[0][0]
    window_label = (
        iv.window_label(percentile_years, ranked)
        if percentile_years > 0 else f"{start.year} 年以来"
    )
    show_full = percentile_years > 0 and not ranked.truncated and len(points) < len(all_points)
    if abs(latest / med - 1) <= 0.02:
        where = f"接近 {window_label}中位数 {med:.1f} 倍"
    else:
        where = f'{"低于" if latest < med else "高于"} {window_label}中位数 {med:.1f} 倍'
    head = f"估值：PE TTM {latest:.1f} 倍，{where}（处于 {rank:.0f}% 分位）。"
    full_note = ""
    if show_full:
        all_values = [v for _, v in all_points]
        full_med = statistics.median(all_values)
        full_rank = iv.percentile_rank(latest, all_values)
        full_note = (f'全样本自 {all_points[0][0].isoformat()} 起中位数 {full_med:.1f} 倍'
                     f'（{full_rank:.0f}% 分位）；')
    detail = (f'{source + "，" if source else ""}{start.isoformat()} 至 {obs_day.isoformat()} 共 {len(values)} 个观测，'
              f'四分位区间 {q1:.1f}–{q3:.1f} 倍；{full_note}最新观测 {obs_day.isoformat()}。PE 只作估值参考，不参与牛熊判定。')
    return head, detail


# ---------------------------------------------------------------- P/E percentile chart

TURN_MAX_GAP_DAYS = 10   # same as pe_decompose.DEFAULT_MAX_GAP_DAYS


def _pe_decompose():
    """Import the sibling pe_decompose module (turning-point P/E estimate)."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import pe_decompose
    return pe_decompose


def pe_percentile_points(pe: list | None, as_of: str | None,
                         percentile_years: int = DEFAULT_PERCENTILE_YEARS) -> list[dict]:
    """Rolling percentile of every P/E observation up to ``as_of``: each reading is
    ranked within the trailing ``percentile_years`` window ending on its own date
    (shared ``index_valuation.windowed_percentile``, observation included), so the
    last point equals the 估值 takeaway. Points without 20 observations are dropped;
    ``trunc`` flags windows shorter than requested (the sample starts later)."""
    iv = _shared_valuation()
    cutoff = _day(as_of) if as_of else None
    points = sorted((d, v) for d, v in (pe or []) if cutoff is None or d <= cutoff)
    if not points:
        return []
    series = iv.Series([d for d, _ in points], [v for _, v in points])
    out = []
    for day, value in points:
        ranked = iv.windowed_percentile(value, series, day, percentile_years)
        if ranked is not None:
            out.append({"date": day, "pe": value, "pct": ranked.percentile,
                        "trunc": ranked.truncated, "window_start": ranked.window_start})
    return out


def pe_turning_points(segments: list[dict], pe: list | None, prices: list | None,
                      percentile_years: int = DEFAULT_PERCENTILE_YEARS) -> list[dict]:
    """P/E percentile at each finished turning point (bull end = peak, bear end =
    trough), computed exactly like pe_decompose's valuation cell: the turning-point
    P/E (rescaled by price from the latest earlier observation, ``est``) ranked
    among observations strictly before that day. The running cycle's provisional
    extreme is skipped."""
    if not pe:
        return []
    pdm = _pe_decompose()
    ordered = sorted(pe)
    series = pdm.PeSeries([d for d, _ in ordered], [v for _, v in ordered])
    closes = pdm.Closes.of(prices) if prices else None
    exact = {p.date: p.close for p in prices} if prices else {}
    out = []
    for c in segments:
        if c["current"]:
            continue
        day = _day(c["end"])
        close = exact.get(day) or c.get("end_close")
        turn = (pdm.pe_at_turn(day, close, series, closes, TURN_MAX_GAP_DAYS)
                if closes is not None and close else None)
        if turn is None:
            observed = series.at(day, TURN_MAX_GAP_DAYS)
            if observed is None:
                continue
            turn = (observed[1], None, observed[0] != day)
        value, _, estimated = turn
        ranked = series.percentile_ranked(value, day, percentile_years)
        if ranked is None:
            continue
        out.append({"date": day, "kind": "peak" if c["kind"] == "bull" else "trough",
                    "seq": c["seq"], "pe": value, "est": estimated, "pct": ranked.percentile,
                    "trunc": ranked.truncated, "window_start": ranked.window_start})
    return out


def pe_percentile_chart(points: list[dict], turns: list[dict], segments: list[dict],
                        position: dict | None, pending: bool, source: str | None,
                        percentile_years: int = DEFAULT_PERCENTILE_YEARS) -> tuple[str, dict]:
    """Rolling P/E percentile line (0-100%) over the bull/bear bands, with the
    finished peaks/troughs marked. Returns the figure and the hover payload."""
    if len(points) < 2:
        return "", {}
    iv = _shared_valuation()
    w, h, left, right, top, bottom = 960, 210, 58, 16, 14, 28
    first = points[0]["date"]
    last = max(points[-1]["date"], _day(position["date"]) if position else points[-1]["date"])
    x0, x1 = first.toordinal(), last.toordinal()

    def x(d: date) -> float:
        return left + (d.toordinal() - x0) / max(x1 - x0, 1) * (w - left - right)

    def y(p: float) -> float:
        return top + (100 - p) / 100 * (h - top - bottom)

    bands = []
    for c in segments:
        s, e = max(_day(c["start"]), first), min(_day(c["end"]), last)
        if e <= s:
            continue
        cls = c["kind"] + (" pending" if c["current"] and pending and c["kind"] == "bull" else "")
        bands.append(f'<rect class="band {cls}" x="{x(s):.1f}" y="{top}" width="{max(x(e) - x(s), 0.8):.1f}" '
                     f'height="{h - top - bottom}"/>')
    grid = "".join(
        f'<line class="grid{"" if t == 50 else " faint"}" x1="{left}" x2="{w - right}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
        f'<text class="tick" x="{left - 6}" y="{y(t) + 4:.1f}" text-anchor="end">{t}%</text>'
        for t in (0, 25, 50, 75, 100))
    years = x1 // 365 - x0 // 365
    step = next(s for s in (1, 2, 5, 10, 20) if years / s <= 12)
    year_ticks = "".join(
        f'<text class="tick" x="{x(date(yr, 1, 1)):.1f}" y="{h - 8}" text-anchor="middle">{yr}</text>'
        for yr in range(first.year + 1, last.year + 1) if yr % step == 0)

    # Split the line where the window switches between short-sample and full.
    runs, run = [], [points[0]]
    for prev, cur in zip(points, points[1:]):
        if cur["trunc"] != prev["trunc"]:
            runs.append(run)
            run = [prev]
        run.append(cur)
    runs.append(run)
    lines = "".join(
        f'<polyline class="pct-line{" trunc" if r[-1]["trunc"] else ""}" '
        f'points="{" ".join(f"{x(p["date"]):.1f},{y(p["pct"]):.1f}" for p in r)}"/>' for r in runs)

    latest = points[-1]
    lx, lyv = x(latest["date"]), y(latest["pct"])
    latest_below = False   # flipped when a turning label sits right next to the latest point
    marks, hits, turn_data = [], [], []
    for t in turns:
        if not first <= t["date"] <= last:
            continue
        cx, cy = x(t["date"]), y(t["pct"])
        anchor, lx_t = "middle", cx
        ly = cy + 15 if t["kind"] == "trough" else cy - 8
        if abs(cx - lx) < 60:
            # Share the right edge with the latest label: one goes above, the other below.
            anchor, lx_t = "end", cx - 8
            ly = cy - 8 if cy <= lyv else cy + 15
            latest_below = cy <= lyv
        if ly < top + 4:
            ly = cy + 15
        elif ly > h - bottom - 2:
            ly = cy - 8
        marks.append(f'<circle class="turn {t["kind"]}" cx="{cx:.1f}" cy="{cy:.1f}" r="4"/>'
                     f'<text class="annot" x="{lx_t:.1f}" y="{ly:.1f}" text-anchor="{anchor}">{t["pct"]:.0f}%</text>')
        i = len(turn_data)
        turn_data.append({"t": f'{"牛市峰值" if t["kind"] == "peak" else "熊市谷底"} {t["seq"]}',
                          "d": t["date"].isoformat(), "v": round(t["pe"], 1), "est": t["est"],
                          "p": round(t["pct"], 1), "ws": t["window_start"].isoformat(), "tr": t["trunc"]})
        hits.append(f'<circle class="hit" data-g="turn" data-i="{i}" cx="{cx:.1f}" cy="{cy:.1f}" r="9"/>')

    label_y = min(lyv + 18, h - bottom - 3) if latest_below or lyv <= 30 else lyv - 9
    latest_svg = (f'<circle class="latest" cx="{lx:.1f}" cy="{lyv:.1f}" r="4.5"/>'
                  f'<text class="annot strong" x="{lx - 8:.1f}" y="{label_y:.1f}" '
                  f'text-anchor="end">最新 {latest["pct"]:.0f}%</text>')
    hover = (f'<line class="xhair" x1="0" x2="0" y1="{top}" y2="{h - bottom}" style="display:none"/>'
             f'<circle class="xdot" r="4" cx="0" cy="0" style="display:none"/>'
             f'<rect class="pe-hit" x="{left}" y="{top}" width="{w - left - right}" height="{h - top - bottom}"/>')
    label = iv.window_label(percentile_years)
    svg = (f'<svg class="pe-pct" viewBox="0 0 {w} {h}" role="img" '
           f'aria-label="滚动{label} TTM P/E 分位：0% 为窗口内最低，100% 为最高；圆点为历次牛市峰值与熊市谷底">'
           f'{"".join(bands)}{grid}{year_ticks}{lines}{"".join(marks)}{latest_svg}{hover}{"".join(hits)}</svg>')
    has_trunc = any(p["trunc"] for p in points)
    window_text = "扩展窗口（每点用此前全部观测）" if percentile_years <= 0 else f"滚动 {label}窗口"
    legend = ('<div class="legend"><span><i class="sw line"></i>P/E 分位</span>'
              + (f'<span><i class="sw line trunc"></i>样本不足 {label}（按已有样本计）</span>' if has_trunc else "")
              + '<span><i class="sw dot peak"></i>牛市峰值</span><span><i class="sw dot trough"></i>熊市谷底</span>'
              + '<span><i class="sw bull"></i>牛市</span><span><i class="sw bear"></i>熊市</span></div>')
    caption = (f'估值分位 · {window_text} · TTM P/E 严格低于占比（与 monitor-index-valuation 同口径）'
               + (f' · {esc(source)}' if source else ''))
    rows = "".join(
        f'<tr><td>{t["date"].isoformat()}</td><td>{"牛市峰值" if t["kind"] == "peak" else "熊市谷底"} {esc(t["seq"])}</td>'
        f'<td>{"≈" if t["est"] else ""}{t["pe"]:.1f}</td><td>{t["pct"]:.1f}%</td>'
        f'<td>{t["window_start"].isoformat()}{"（不足窗口）" if t["trunc"] else ""}</td></tr>'
        for t in reversed(turns))
    table = (f'<details class="table-view"><summary>峰谷 P/E 分位明细（{len(turns)} 个）</summary><table>'
             f'<tr><th>日期</th><th>拐点</th><th>P/E</th><th>分位</th><th>窗口起点</th></tr>{rows}</table></details>'
             if turns else "")
    note = (f'<p class="note">每个周度观测按它之前 {label}（含当期）的观测排位，0% 为窗口内最低、100% 为最高；最新一点即一分钟结论里的估值分位。'
            + (f'虚线段样本不足 {label}，按 {points[0]["window_start"].isoformat()} 起的已有样本计。' if has_trunc else '')
            + '圆点按拐点 P/E（≈ 为按价格比例从此前最近观测估算，假设盈利不变）、只用拐点之前的观测排位，与报告“估值格”同口径。'
              'P/E 只作估值注释，不参与牛熊判定。</p>')
    figure = (f'<figure class="chart pe-chart"><figcaption>{caption}</figcaption>{legend}{svg}</figure>{note}{table}')
    payload = {"pts": [{"x": round(x(p["date"]), 1), "y": round(y(p["pct"]), 1), "d": p["date"].isoformat(),
                        "v": round(p["pe"], 1), "p": round(p["pct"], 1),
                        **({"ws": p["window_start"].isoformat()} if p["trunc"] else {})} for p in points],
               "turn": turn_data, "label": label}
    return figure, payload


def merge_takeaways(items: list[tuple[str, str]], computed: dict[str, tuple[str, str]]) -> list[tuple[str, str]]:
    """Report takeaways headed 天数… / 估值… are replaced in place by the computed lines
    (a report line without a computed counterpart is kept); computed lines the report
    lacks are appended, and a missing 估值 line falls back to PE_MISSING."""
    left = dict(computed)
    merged, seen = [], set()
    for head, detail in items:
        prefix = next((p for p in COMPUTED_PREFIXES if head.startswith(p)), None)
        if prefix:
            seen.add(prefix)
        if prefix is None or prefix not in computed:
            merged.append((head, detail))
        elif prefix in left:
            merged.append(left.pop(prefix))
    merged += [left[p] for p in COMPUTED_PREFIXES if p in left]
    if "估值" not in computed and "估值" not in seen:
        merged.append(PE_MISSING)
    return merged


def _threshold_text(threshold: float) -> str:
    pct_val = threshold * 100
    return f"{pct_val:.0f}%" if abs(pct_val - round(pct_val)) < 1e-9 else f"{pct_val:.2f}".rstrip("0").rstrip(".") + "%"


def render_page(bull: dict | None, bear: dict | None, bull_href: str | None, bear_href: str | None,
                prices: list | None = None, pe: list | None = None, pe_source: str | None = None,
                threshold: float = THRESHOLD, guard_days: int = DEFAULT_GUARD_DAYS,
                percentile_years: int = DEFAULT_PERCENTILE_YEARS) -> str:
    base = bull or bear
    if base is None:
        raise ValueError("至少需要一份牛市或熊市报告")
    status_cls, status_icon, status_title, lead = _status(bull, bear)
    position = (lead or base).get("position") or next(
        (r["position"] for r in (bull, bear) if r and r.get("position")), None)
    pending = bool(position and position.get("pending"))
    current = next((c for c in lead["cycles"] if c["current"]), None) if lead else None

    tiles = []
    if current:
        kind_text = "反弹" if pending and lead["kind"] == "bull" else KIND_TEXT[lead["kind"]]
        mean = lead["mean"]
        ratio = (f' · 约为均值的 {current["amp"] / mean["amp"] * 100:.0f}%' if mean and mean["amp"] else "")
        tiles.append(tile(f"本轮{kind_text}幅度", pct(current["amp"]), f'{esc(current["start"])} 起{ratio}',
                          lead["kind"]))
        tiles.append(tile("本轮已持续", days_text(current["days"]), f'至 {esc(current["end"])}（暂定极值日）'))
    for report in (bull, bear):
        if report and report["mean"]:
            n = len([c for c in report["cycles"] if not c["current"]])
            tiles.append(tile(f'{KIND_TEXT[report["kind"]]}均值（{n} 轮）', pct(report["mean"]["amp"]),
                              f'平均持续 {days_text(report["mean"]["days"])}', report["kind"]))
    thresh_text = _threshold_text(threshold)
    confirm = (lead or base)["confirm"]
    if confirm:
        tiles.append(tile(f'{confirm["kind"]}确认线', esc(confirm["level"]),
                          f"收盘触及即确认转向（close-to-close {thresh_text}）", "confirm"))

    computed = {}
    pe_item = pe_takeaway(pe, (lead or base)["data_date"], pe_source,
                          percentile_years=percentile_years)
    if pe_item:
        computed["估值"] = pe_item
    other = bear if lead is bull else bull
    days_item = days_takeaway(lead, other, pending)
    if days_item:
        computed["天数"] = days_item
    takeaways = []
    for i, (head, detail) in enumerate(merge_takeaways((lead or base)["takeaways"], computed), 1):
        body = (f'<details><summary>{inline_md(head)}</summary><p>{inline_md(detail)}</p></details>'
                if detail else f'<p class="solo">{inline_md(head)}</p>')
        takeaways.append(f'<li><span class="num">{i}</span>{body}</li>')

    voided = (bear or {}).get("voided") or (bull or {}).get("voided") or []
    segments = build_segments(bull, bear)
    timeline, void_data = timeline_chart(segments, position, prices, voided, pending)
    pe_chart, pe_data = pe_percentile_chart(
        pe_percentile_points(pe, (lead or base)["data_date"], percentile_years),
        pe_turning_points(segments, pe, prices, percentile_years),
        segments, position, pending, pe_source, percentile_years=percentile_years)
    bull_html, bull_data = _side_section(bull, "bull", bull_href)
    bear_html, bear_data = _side_section(bear, "bear", bear_href)
    seg_data = [{"seq": f'{KIND_TEXT[c["kind"]]} {c["seq"]}', "s": c["start"], "e": c["end"], "d": c["days"],
                 "a": c["amp"], "c": c["cause"], "cur": c["current"]} for c in segments]
    payload = json.dumps({"bull": bull_data, "bear": bear_data, "seg": seg_data, "void": void_data,
                          "turn": pe_data.get("turn", []), "pe": pe_data},
                         ensure_ascii=False).replace("</", "<\\/")
    headline = (lead or base)["headline"]
    verdict_sub = ("" if headline.rstrip("。") == status_title
                   else f'<div class="verdict-sub">{inline_md(headline)}</div>')
    links = "".join(f'<a class="md-link" href="{h_}">{icon("doc")}{label}</a>'
                    for h_, label in ((bull_href, "牛市完整报告"), (bear_href, "熊市完整报告")) if h_)
    guard_label = "半年" if guard_days == DEFAULT_GUARD_DAYS else f"{guard_days} 天"
    eyebrow_void = f" · {guard_label}内失败的反弹作废" if guard_days > 0 else " · 未启用失败反弹作废"
    footer_void = (
        f"涨满 {thresh_text} 后{guard_label}内跌破起涨点、且没超过前一轮熊市起点的反弹作废并入熊市；"
        if guard_days > 0 else ""
    )
    void_note = (f'<p class="note">熊市里涨满 {thresh_text} 但{guard_label}内又跌破起涨点、且没超过熊市起点的反弹已作废、并入熊市'
                 f'（共 {len(voided)} 段，图中空心圆标出见顶位置）。</p>' if voided and guard_days > 0 else "")
    dates = [r["data_date"] for r in (bull, bear) if r and r["data_date"]]
    analysis = [r["analysis_date"] for r in (bull, bear) if r and r["analysis_date"]]

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(base["name"])} 牛熊周期速览 {esc(max(analysis, default=""))}</title>
<style>{CSS}</style></head>
<body><main>
<p class="eyebrow">指数牛熊周期速览 · 收盘价 close-to-close {thresh_text} 反转确认{eyebrow_void}</p>
<section class="panel">
  <header class="panel-head">
    <div><h1>{esc(base["name"])} · 牛熊周期</h1>
    <p class="meta">分析 {esc(max(analysis, default="—"))} · 数据截至 {esc(max(dates, default="—"))}</p></div>
    <div class="links">{links}</div>
  </header>
  <div class="verdict {status_cls}">
    <div class="verdict-icon">{icon(status_icon, 30)}</div>
    <div><div class="verdict-title">{status_title}</div>
    {verdict_sub}</div>
  </div>
  {position_block(position, threshold=threshold)}
  {timeline}
  {void_note}
  {pe_chart}
  <div class="tiles">{"".join(tiles)}</div>
  <h3>一分钟结论</h3>
  <ol class="takeaways">{"".join(takeaways)}</ol>
  <div class="sides">{bull_html}{bear_html}</div>
  <p class="note">本轮终止日为截至数据日的暂定极值日，尚未确认最终峰/谷，不计入历史均值。</p>
</section>
<footer>口径：指数收盘价 close-to-close 反转 {thresh_text} 确认牛熊；{footer_void}持续天数为自然日；P/E 只作估值注释，不参与判定。原因、估值与来源见完整报告。<br>
本表为公开数据的客观整理与周期统计，不构成投资建议。</footer>
</main><div id="tip" role="tooltip"></div>
<script type="application/json" id="cycle-data">{payload}</script>
<script>{JS}</script></body></html>
"""


CSS = """
:root{color-scheme:light;--bg:#f6f6f4;--surface:#ffffff;--text:#191919;--muted:#666666;--line:#e3e3e0;
--bull:#257de0;--bear:#ec4647;--good-ink:#006c10;--crit-ink:#b42324;--warning:#fbb315;--warn-ink:#8a5a00;--neutral:#8a8a8a}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#111111;--surface:#191919;--text:#efefef;--muted:#9c9c9c;
--line:#2e2e2e;--bull:#338ced;--bear:#eb6263;--good-ink:#3ccf55;--crit-ink:#f07071;--warn-ink:#fbb315}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Segoe UI",sans-serif}
main{max-width:1080px;margin:0 auto;padding:28px 20px 48px}
.eyebrow{margin:0;color:var(--muted);font-size:13px}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:22px;margin-top:12px}
.panel-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.panel-head h1{margin:0;font-size:22px}.meta{margin:2px 0 0;color:var(--muted);font-size:13px}
.links{display:flex;gap:8px;flex-wrap:wrap}
.md-link{display:inline-flex;align-items:center;gap:6px;padding:7px 12px;border-radius:8px;border:1px solid var(--line);
color:var(--text);text-decoration:none;font-size:14px;white-space:nowrap}.md-link:hover{border-color:var(--bull);color:var(--bull)}
.icon{flex:none;vertical-align:-3px}
.verdict{display:flex;gap:14px;margin:18px 0 14px;padding:14px 16px;border-radius:12px;border-left:5px solid var(--neutral);
background:color-mix(in srgb,var(--neutral) 9%,transparent)}
.verdict.bull{border-color:var(--bull);background:color-mix(in srgb,var(--bull) 9%,transparent)}
.verdict.bear{border-color:var(--bear);background:color-mix(in srgb,var(--bear) 9%,transparent)}
.verdict-icon{color:var(--muted)}.bull .verdict-icon{color:var(--bull)}.bear .verdict-icon{color:var(--crit-ink)}
.verdict-title{font-size:20px;font-weight:650}.verdict-sub{color:var(--muted);font-size:14px}
.verdict.pending{border-left-style:dashed}
.position.pending{border-style:dashed}.pos-note{margin:2px 0 8px;font-size:12px;color:var(--muted)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.tile{padding:12px 14px;border:1px solid var(--line);border-radius:10px}
.tile-label{font-size:13px;color:var(--muted)}.tile-value{font-size:26px;font-weight:650;line-height:1.3}
.tile.bull .tile-value{color:var(--bull)}.tile.bear .tile-value{color:var(--crit-ink)}
.tile.confirm{border-style:dashed}.tile-sub{font-size:13px;color:var(--muted)}
.position{margin:0 0 14px;padding:12px 14px 4px;border:1px solid var(--line);border-radius:10px}
.pos-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px}.pos-head .icon{color:var(--muted);align-self:center}
.pos-label{font-size:13px;color:var(--muted)}.pos-value{font-size:22px;font-weight:650;font-variant-numeric:tabular-nums}
.pos-sub{font-size:13px;color:var(--muted)}.pos-sub b{color:var(--text);font-weight:600}
.position>svg{width:100%;height:auto;display:block;overflow:visible}
.track{stroke:var(--line);stroke-width:6;stroke-linecap:round}.span{stroke:var(--neutral);stroke-width:6;stroke-linecap:round;opacity:.55}
.confirm-mark{stroke-width:2;stroke-dasharray:3 3}.confirm-mark.bear{stroke:var(--bear)}.confirm-mark.bull{stroke:var(--bull)}
.extreme-mark{stroke:var(--muted);stroke-width:2}.latest{fill:var(--text);stroke:var(--surface);stroke-width:2}
h3{font-size:16px;margin:22px 0 10px}
.takeaways{list-style:none;padding:0;margin:0;display:grid;gap:8px}
.takeaways li{display:flex;gap:10px;align-items:flex-start}
.num{flex:none;width:22px;height:22px;border-radius:50%;background:var(--text);color:var(--surface);font-size:12px;
display:flex;align-items:center;justify-content:center;margin-top:2px}
.takeaways details,.takeaways .solo{flex:1;margin:0}
.takeaways summary{cursor:pointer;font-weight:600}.takeaways details p{margin:4px 0 0;color:var(--muted);font-size:14px}
.charts{display:grid;gap:8px}.chart{margin:0}.chart figcaption{font-size:13px;color:var(--muted);margin-bottom:2px}
.chart svg{width:100%;height:auto;display:block;overflow:visible}
.grid{stroke:var(--line);stroke-width:1}.axis{stroke:var(--muted);stroke-width:1}
.tick{fill:var(--muted);font-size:11px;font-variant-numeric:tabular-nums}.annot{fill:var(--text);font-size:11px;paint-order:stroke;stroke:var(--surface);stroke-width:3px;stroke-linejoin:round}.annot.strong{font-weight:650}
.threshold{stroke:var(--muted);stroke-width:1;stroke-dasharray:4 4}
.bar.bull{fill:color-mix(in srgb,var(--bull) 45%,var(--surface))}.bar.bear{fill:color-mix(in srgb,var(--bear) 45%,var(--surface))}
.bar.bull.current{fill:var(--bull)}.bar.bear.current{fill:var(--bear)}
.bar.hover{stroke:var(--text);stroke-width:1.5}
.hit{fill:transparent;cursor:crosshair}
.note{font-size:13px;color:var(--muted);margin:8px 0 0}
.timeline{margin:4px 0 6px}.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;color:var(--muted);margin:2px 0 4px}
.sw{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:5px;vertical-align:-2px}
.sw.bull{background:color-mix(in srgb,var(--bull) 22%,var(--surface));border:1.5px solid var(--bull)}
.sw.bear{background:color-mix(in srgb,var(--bear) 22%,var(--surface));border:1.5px solid var(--bear)}
.sw.pending{background:transparent;border:1.5px dashed var(--bull)}
.sw.void{border-radius:50%;background:var(--surface);border:1.5px solid var(--text)}
.band.bull{fill:color-mix(in srgb,var(--bull) 11%,transparent)}.band.bear{fill:color-mix(in srgb,var(--bear) 11%,transparent)}
.band.current{fill-opacity:1}.band.pending{fill:color-mix(in srgb,var(--bull) 6%,transparent);stroke:var(--bull);stroke-dasharray:3 3;stroke-width:1}
.band.hover{fill-opacity:1;stroke:var(--text);stroke-width:1}
.grid.faint{stroke-opacity:.5}
.pline{fill:none;stroke-width:1.6;stroke-linejoin:round;stroke-linecap:round}.pline.bull{stroke:var(--bull)}.pline.bear{stroke:var(--bear)}
.pline.tail{stroke:var(--muted);stroke-dasharray:4 3}
.void-mark{fill:var(--surface);stroke:var(--text);stroke-width:1.5}
.pe-chart{margin:14px 0 2px}
.pct-line{fill:none;stroke:var(--text);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.pct-line.trunc{stroke:var(--muted);stroke-dasharray:4 3}
.turn{stroke:var(--surface);stroke-width:2}.turn.peak{fill:var(--bull)}.turn.trough{fill:var(--bear)}
.xhair{stroke:var(--muted);stroke-width:1}.xdot{fill:var(--text);stroke:var(--surface);stroke-width:2}
.pe-hit{fill:transparent;cursor:crosshair}
.sw.line{height:0;border-radius:0;border-top:2px solid var(--text);vertical-align:3px}
.sw.line.trunc{border-top:2px dashed var(--muted)}
.sw.dot{border-radius:50%;width:9px;height:9px}.sw.dot.peak{background:var(--bull)}.sw.dot.trough{background:var(--bear)}
.sides{display:grid;gap:10px;margin-top:6px}.side h3{margin-bottom:6px}.side+.side{border-top:1px solid var(--line);padding-top:4px}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.h-sub{font-size:13px;font-weight:400;color:var(--muted)}.h-sub a{color:inherit}
@media (max-width:900px){.pair{grid-template-columns:1fr}}
.table-view{margin-top:16px;font-size:14px}.table-view summary{cursor:pointer;color:var(--muted)}
table{border-collapse:collapse;margin-top:8px;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:5px 8px;border-bottom:1px solid var(--line);text-align:right;vertical-align:top}
th:first-child,td:first-child,td.cause,th:last-child{text-align:left}th{color:var(--muted);font-weight:500}
tr.current td{font-weight:650}
#tip{position:fixed;pointer-events:none;z-index:9;display:none;max-width:320px;padding:8px 10px;border-radius:8px;background:var(--surface);
border:1px solid var(--line);box-shadow:0 4px 16px rgba(0,0,0,.14);font-size:13px;line-height:1.5}
footer{margin-top:28px;color:var(--muted);font-size:13px}
@media (max-width:640px){.panel{padding:16px}.panel-head{flex-direction:column}}
"""

JS = """
const DATA = JSON.parse(document.getElementById('cycle-data').textContent);
const tip = document.getElementById('tip');
const pct = v => (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(2) + '%';
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const marked = (g, i) => document.querySelectorAll(`.bar[data-g="${g}"][data-i="${i}"], .band[data-g="${g}"][data-i="${i}"]`);
document.querySelectorAll('.hit').forEach(el => {
  const g = el.dataset.g, i = +el.dataset.i;
  el.addEventListener('mouseenter', () => {
    const d = (DATA[g] || [])[i];
    if (!d) return;
    marked(g, i).forEach(b => b.classList.add('hover'));
    tip.innerHTML = g === 'turn'
      ? `<b>${esc(d.t)}</b><br>${esc(d.d)} · PE TTM ${d.est ? '≈' : ''}${d.v.toFixed(1)} 倍<br>` +
        `${esc(DATA.pe.label)}分位 ${d.p.toFixed(1)}%` +
        `<br><span style="opacity:.75">窗口自 ${esc(d.ws)}${d.tr ? '（样本不足）' : ''}，只用拐点之前的观测</span>`
      : `<b>${esc(d.seq)}${d.cur ? '（进行中）' : ''}</b><br>${esc(d.s)} → ${esc(d.e)}<br>` +
        `${Math.round(d.d).toLocaleString()} 天 · ${pct(d.a)}` + (d.c ? `<br><span style="opacity:.75">${esc(d.c)}</span>` : '');
    tip.style.display = 'block';
  });
  el.addEventListener('mousemove', e => place(e));
  el.addEventListener('mouseleave', () => {
    tip.style.display = 'none';
    document.querySelectorAll('.hover').forEach(b => b.classList.remove('hover'));
  });
});
function place(e) {
  tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + 'px';
  tip.style.top = (e.clientY + 14) + 'px';
}
const peSvg = document.querySelector('svg.pe-pct');
const PTS = (DATA.pe && DATA.pe.pts) || [];
if (peSvg && PTS.length) {
  const hair = peSvg.querySelector('.xhair'), dot = peSvg.querySelector('.xdot'), area = peSvg.querySelector('.pe-hit');
  area.addEventListener('mousemove', e => {
    const at = new DOMPoint(e.clientX, e.clientY).matrixTransform(peSvg.getScreenCTM().inverse());
    let lo = 0, hi = PTS.length - 1;
    while (lo < hi) { const m = (lo + hi) >> 1; if (PTS[m].x < at.x) lo = m + 1; else hi = m; }
    if (lo > 0 && Math.abs(PTS[lo - 1].x - at.x) < Math.abs(PTS[lo].x - at.x)) lo--;
    const d = PTS[lo];
    hair.setAttribute('x1', d.x); hair.setAttribute('x2', d.x); hair.style.display = '';
    dot.setAttribute('cx', d.x); dot.setAttribute('cy', d.y); dot.style.display = '';
    tip.innerHTML = `<b>${esc(d.d)}</b><br>PE TTM ${d.v.toFixed(1)} 倍 · ${esc(DATA.pe.label)}分位 ${d.p.toFixed(1)}%` +
      (d.ws ? `<br><span style="opacity:.75">样本自 ${esc(d.ws)}，不足 ${esc(DATA.pe.label)}</span>` : '');
    tip.style.display = 'block';
    place(e);
  });
  area.addEventListener('mouseleave', () => { tip.style.display = 'none'; hair.style.display = 'none'; dot.style.display = 'none'; });
}
"""


# ---------------------------------------------------------------- cli

def kind_from_path(path: Path) -> str | None:
    if "-bull-" in path.name or path.name.startswith("bull-"):
        return "bull"
    if "-bear-" in path.name or path.name.startswith("bear-"):
        return "bear"
    return None


def sibling_report(path: Path, kind: str) -> Path:
    a, b = ("bull", "bear") if kind == "bull" else ("bear", "bull")
    return path.with_name(path.name.replace(f"-{a}-", f"-{b}-", 1) if f"-{a}-" in path.name
                          else path.name.replace(f"{a}-", f"{b}-", 1))


def combined_path(path: Path, kind: str) -> Path:
    """monitor-index-cycle-bull-SOX-2026-12-22.md -> monitor-index-cycle-SOX-2026-12-22.html"""
    name = (path.name.replace(f"-{kind}-", "-", 1) if f"-{kind}-" in path.name
            else path.name.replace(f"{kind}-", "", 1))
    return path.with_name(name).with_suffix(".html")


def href(target: Path, out: Path) -> str:
    return quote(os.path.relpath(target.resolve(), out.resolve().parent).replace(os.sep, "/"))


def run(argv: list[str]) -> Path:
    parser = argparse.ArgumentParser(
        description="Render one HTML page per index from its bull and bear cycle reports: status, "
                    "position gauge, full-history bull/bear chart, per-cycle charts and Markdown links.")
    parser.add_argument("--report", required=True,
                        help="either monitor-index-cycle-{bull|bear}-{CODE}-{YYYY-MM-DD}.md; the sibling table is found automatically")
    parser.add_argument("--cycles-json",
                        help="optional JSON output from calculate_cycles.py --format json; supplies structured "
                             "position/pending/confirm lines, voided rallies, exact turning closes and params "
                             "without relying on Markdown regexes")
    parser.add_argument("--prices-file",
                        help="optional date,close CSV of the same index; draws the real weekly line and "
                             "marks voided rallies (otherwise turning points are chained from the tables)")
    parser.add_argument("--pe-file",
                        help="optional date,pe CSV of the same index (same source and method); adds the "
                             "PE TTM vs historical-median takeaway and the rolling P/E percentile chart "
                             "(peaks/troughs marked)")
    parser.add_argument("--pe-column", default="pe", help="P/E column in --pe-file (default: pe)")
    parser.add_argument("--pe-source", help="source label for the P/E series, e.g. 'StockCheck SOX.GI 周度'")
    parser.add_argument("--percentile-years", type=int, default=DEFAULT_PERCENTILE_YEARS,
                        help="trailing years for P/E median/percentile window, aligned with pe_decompose.py "
                             "(default: 10; 0 = full series)")
    parser.add_argument("--threshold", type=float, default=None,
                        help="close-to-close reversal threshold used in the reports (default: cycles JSON params or 0.20)")
    parser.add_argument("--guard-days", type=int, default=None,
                        help="failed-rally guard days used in the reports (default: cycles JSON params or 180; 0 = disabled)")
    parser.add_argument("--output", help="HTML path (default: monitor-index-cycle-{CODE}-{YYYY-MM-DD}.html next to the reports)")
    args = parser.parse_args(argv)

    cycles_data = None
    if args.cycles_json:
        cycles_data = json.loads(Path(args.cycles_json).read_text(encoding="utf-8"))

    use_json = cycles_data is not None
    report_path = Path(args.report)
    kind = kind_from_path(report_path)
    first = parse_report(report_path.read_text(encoding="utf-8"), kind,
                         allow_missing_table=use_json, parse_structured=not use_json)
    kind = first["kind"]
    sibling_md = sibling_report(report_path, kind)
    has_sibling = sibling_md.exists() and sibling_md != report_path
    second = (parse_report(sibling_md.read_text(encoding="utf-8"), "bear" if kind == "bull" else "bull",
                           allow_missing_table=use_json, parse_structured=not use_json)
              if has_sibling else None)
    bull, bear = (first, second) if kind == "bull" else (second, first)
    bull_md, bear_md = (report_path, sibling_md) if kind == "bull" else (sibling_md, report_path)
    has_bull_md = bull is not None
    has_bear_md = bear is not None
    if use_json:
        bull, bear = apply_cycles_data(bull, bear, cycles_data)
    out = Path(args.output) if args.output else combined_path(report_path, kind)

    prices = None
    if args.prices_file:
        from calculate_cycles import load_prices
        prices = load_prices(Path(args.prices_file))
    pe = None
    if args.pe_file:
        from pe_decompose import load_pe
        series = load_pe(Path(args.pe_file), pe_column=args.pe_column)
        pe = list(zip(series.dates, series.values))

    json_params = cycles_data.get("params", {}) if isinstance(cycles_data, dict) else {}
    threshold = args.threshold if args.threshold is not None else float(json_params.get("threshold", THRESHOLD))
    guard_days = args.guard_days if args.guard_days is not None else int(json_params.get("guard_days", DEFAULT_GUARD_DAYS))

    if not 0 < threshold < 1:
        raise ValueError("threshold must be between 0 and 1")
    if guard_days < 0:
        raise ValueError("guard-days must be zero or positive")
    if args.percentile_years < 0:
        raise ValueError("percentile-years must be zero or positive")

    page = render_page(bull, bear,
                       href(bull_md, out) if has_bull_md else None,
                       href(bear_md, out) if has_bear_md else None,
                       prices, pe, args.pe_source,
                       threshold=threshold, guard_days=guard_days,
                       percentile_years=args.percentile_years)
    for path in (report_path, *([sibling_md] if has_sibling else [])):
        require_clean(path.read_text(encoding="utf-8"), path.name)
    require_clean(page, out.name)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


if __name__ == "__main__":
    try:
        print(run(sys.argv[1:]))
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"error: {exc}")

#!/usr/bin/env python3
"""Render a concise, chart-backed HTML page for one index bull/bear cycle report.

Reads a finished cycle Markdown report (the table between the cycle-table
markers, the bold 结论 line, and an optional 一分钟白话速读 section) and writes
one self-contained HTML page next to it with the same stem. Cycle reports keep
stable file names and are updated in place, so the page is overwritten in
place too. The page links back to the full Markdown and to the sibling
bull/bear page.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

TABLE_RE = re.compile(r"<!--\s*cycle-table:start\s*-->(.*?)<!--\s*cycle-table:end\s*-->", re.S)
CONFIRM_RE = re.compile(r"(熊市|牛市)确认线[为是]?\s*\*\*([\d,]+(?:\.\d+)?)\*\*")
REF_RE = re.compile(r"\s*\[[A-Z]+\d+\]")
POSITION_RE = re.compile(r"^>\s*\*\*当前位置[：:](.+?)\*\*\s*$", re.M)
NUM = r"[\d,]+(?:\.\d+)?"
THRESHOLD = 0.20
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
        return None
    void = re.search(rf"作废线\s*({NUM})", body)
    settle = re.search(rf"坐实线\s*({NUM})", body)
    settle_date = re.search(r"坐实日\s*(\d{4}-\d{2}-\d{2})", body)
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


def parse_report(text: str, kind: str | None = None) -> dict:
    title_match = re.search(r"^# (.+)$", text, re.M)
    title = title_match.group(1).strip() if title_match else "指数牛熊周期"
    if kind is None:
        kind = "bear" if "熊市" in title else "bull"
    name = re.sub(r"历史(牛市|熊市)周期.*$", "", title).strip() or title

    meta = {}
    for key, pattern in (("analysis_date", r"分析日期[：:]\s*(\d{4}-\d{2}-\d{2})"),
                         ("data_date", r"数据截至\s*(\d{4}-\d{2}-\d{2})")):
        found = re.search(pattern, text)
        meta[key] = found.group(1) if found else ""

    table = TABLE_RE.search(text)
    if not table:
        raise ValueError("报告缺少 <!-- cycle-table:start --> … <!-- cycle-table:end --> 周期表")
    cycles, mean = parse_table(table.group(1), kind)
    completed = [c for c in cycles if not c["current"]]
    if mean is None and completed:
        mean = {"days": sum(c["days"] for c in completed) / len(completed),
                "amp": sum(c["amp"] for c in completed) / len(completed), "note": ""}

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

    confirm = CONFIRM_RE.search(text)
    return {
        "position": parse_position(text),
        "title": title,
        "name": name,
        "kind": kind,
        **meta,
        "headline": conclusion.group(1).strip() if conclusion else takeaways[0][0],
        "takeaways": takeaways,
        "cycles": cycles,
        "mean": mean,
        "confirm": {"kind": confirm.group(1), "level": confirm.group(2)} if confirm else None,
    }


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
              kind: str, fmt) -> str:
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
        bars.append(f'<rect class="{cls}" x="{x - bar_w / 2:.1f}" y="{y0:.1f}" width="{bar_w:.1f}" '
                    f'height="{max(y1 - y0, 0.8):.1f}" rx="2"/>')
        if i == focus:
            ty = y1 + 13 if v < 0 else y0 - 5
            bars.append(f'<text class="annot strong" x="{x:.1f}" y="{ty:.1f}" text-anchor="middle">{focus_label}</text>')
        if i % label_every == 0 or i == focus:
            labels.append(f'<text class="tick" x="{x:.1f}" y="{h - 8}" text-anchor="middle">{esc(c["start"][:4])}</text>')
        hits.append(f'<rect class="hit" data-i="{i}" x="{x - step / 2:.1f}" y="{top}" width="{step:.1f}" '
                    f'height="{h - top - bottom}"/>')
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
    settle_label = f'坐实线 {pend["settle_text"]}'
    svg = (f'<svg viewBox="0 0 {w} 64" role="img" aria-label="最新收盘在作废线与坐实线之间的位置">'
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
    settle_date = f' · 坐实日 <b>{esc(pend["settle_date"])}</b>' if pend["settle_date"] else ""
    sub = (f'{esc(pos["date"])} 收盘 · 距作废线 <b>{pct(to_void)}</b> · 距坐实线 <b>{pct(to_settle)}</b>'
           f'{settle_date} · {pos["confirm_kind"]}确认线 {esc(pos["confirm_text"])}')
    return (f'<div class="position pending"><div class="pos-head">{icon("flag")}'
            f'<span class="pos-label">当前位置 · 牛市待定</span>'
            f'<span class="pos-value">{esc(pos["close_text"])}</span>'
            f'<span class="pos-sub">{sub}</span></div>{svg}'
            f'<p class="pos-note">收盘跌破作废线：这段上涨作废成反弹，上一轮熊市延续；'
            f'收盘超过坐实线，或坐实日之后再创本轮新高：坐实新牛市。</p></div>')


def position_block(pos: dict | None) -> str:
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
        extreme = pos["confirm"] / (1 - THRESHOLD) if bear_line else pos["confirm"] / (1 + THRESHOLD)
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
            f'{svg}</div>')


def tile(label: str, value: str, sub: str = "", extra_cls: str = "") -> str:
    return (f'<div class="tile {extra_cls}"><div class="tile-label">{label}</div>'
            f'<div class="tile-value">{value}</div><div class="tile-sub">{sub}</div></div>')


def render_page(report: dict, md_href: str, sibling_href: str | None) -> str:
    kind, kind_text = report["kind"], KIND_TEXT[report["kind"]]
    cycles, mean = report["cycles"], report["mean"]
    current = next((c for c in cycles if c["current"]), None)
    completed = [c for c in cycles if not c["current"]]
    last_done = completed[-1] if completed else None

    pending = bool(report.get("position") and report["position"].get("pending"))
    if current and pending and kind == "bull":
        status_cls, status_icon = "bull pending", "trend-up"
        status_title = "牛市（待定）"
    elif current:
        status_cls, status_icon = kind, "trend-up" if kind == "bull" else "trend-down"
        status_title = f"{kind_text}进行中"
    elif pending and kind == "bear":
        status_cls, status_icon = "idle", "pause"
        status_title = "熊市暂停：牛市待定"
    else:
        status_cls, status_icon = "idle", "pause"
        status_title = f"当前没有进行中的{kind_text}"

    tiles = []
    if current:
        amp_ratio = f'约为历史均值的 {current["amp"] / mean["amp"] * 100:.0f}%' if mean and mean["amp"] else ""
        day_ratio = f'约为历史均值的 {current["days"] / mean["days"] * 100:.0f}%' if mean and mean["days"] else ""
        tiles.append(tile(f"本轮{kind_text}幅度", pct(current["amp"]),
                          f'{esc(current["start"])} 起 · {amp_ratio}', kind))
        tiles.append(tile("本轮已持续", days_text(current["days"]),
                          f'至 {esc(current["end"])}（暂定极值日）· {day_ratio}'))
    elif last_done:
        tiles.append(tile(f"上一轮{kind_text}幅度", pct(last_done["amp"]),
                          f'{esc(last_done["start"])} → {esc(last_done["end"])}', kind))
        tiles.append(tile(f"上一轮{kind_text}持续", days_text(last_done["days"]),
                          f'已于 {esc(last_done["end"])} 结束'))
    if mean:
        tiles.append(tile(f"历史均值（{len(completed)} 轮）", pct(mean["amp"]),
                          f'平均持续 {days_text(mean["days"])}'))
    if report["confirm"]:
        tiles.append(tile(f'{report["confirm"]["kind"]}确认线', esc(report["confirm"]["level"]),
                          "收盘触及即确认转向（close-to-close 20%）", "confirm"))
    elif completed:
        extreme = (max if kind == "bull" else min)(completed, key=lambda c: c["amp"])
        tiles.append(tile(f'史上{"最大" if kind == "bull" else "最深"}一轮', pct(extreme["amp"]),
                          f'{esc(extreme["start"])} → {esc(extreme["end"])}'))

    takeaways = []
    for i, (head, detail) in enumerate(report["takeaways"], 1):
        body = (f'<details><summary>{inline_md(head)}</summary><p>{inline_md(detail)}</p></details>'
                if detail else f'<p class="solo">{inline_md(head)}</p>')
        takeaways.append(f'<li><span class="num">{i}</span>{body}</li>')

    rows = "".join(
        f'<tr class="{"current" if c["current"] else ""}"><td>{esc(c["seq"])}</td><td>{esc(c["start"])}</td>'
        f'<td>{esc(c["end"])}</td><td>{c["days"]:,.0f}</td><td>{pct(c["amp"])}</td>'
        f'<td class="cause">{esc(c["cause"])}</td></tr>' for c in reversed(cycles))

    data = [{"seq": c["seq"], "s": c["start"], "e": c["end"], "d": c["days"], "a": c["amp"],
             "c": c["cause"], "cur": c["current"]} for c in cycles]
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    other = "熊市" if kind == "bull" else "牛市"
    verdict_sub = ("" if report["headline"].rstrip("。") == status_title
                   else f'<div class="verdict-sub">{inline_md(report["headline"])}</div>')
    sibling = (f'<a class="md-link" href="{sibling_href}">{icon("swap")}看{other}表</a>'
               if sibling_href else "")
    current_note = ("<p class=\"note\">本轮终止日为截至数据日的暂定极值日，尚未确认最终峰/谷，不计入历史均值。</p>"
                    if current else "")

    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(report["name"])} {kind_text}周期速览 {esc(report["analysis_date"])}</title>
<style>{CSS}</style></head>
<body><main>
<p class="eyebrow">指数牛熊周期速览 · 收盘价 close-to-close 20% 反转确认</p>
<section class="panel">
  <header class="panel-head">
    <div><h1>{esc(report["name"])} · 历史{kind_text}周期</h1>
    <p class="meta">分析 {esc(report["analysis_date"])} · 数据截至 {esc(report["data_date"])}</p></div>
    <div class="links">{sibling}<a class="md-link" href="{md_href}">{icon("doc")}查看完整报告</a></div>
  </header>
  <div class="verdict {status_cls}">
    <div class="verdict-icon">{icon(status_icon, 30)}</div>
    <div><div class="verdict-title">{status_title}</div>
    {verdict_sub}</div>
  </div>
  {position_block(report.get("position"))}
  <div class="tiles">{"".join(tiles)}</div>
  <h3>一分钟结论</h3>
  <ol class="takeaways">{"".join(takeaways)}</ol>
  <h3>历次{kind_text}对比</h3>
  <div class="charts">
    {bar_chart("amp", f"每轮{kind_text}幅度（收盘价）", cycles, mean["amp"] if mean else None, kind, lambda v: f"{v:+.0f}%".replace("-", "−"))}
    {bar_chart("days", f"每轮{kind_text}持续天数（自然日）", cycles, mean["days"] if mean else None, kind, lambda v: f"{v:,.0f}")}
  </div>
  {current_note}
  <details class="table-view"><summary>全部 {len(cycles)} 轮{kind_text}明细（新→旧）</summary>
    <table><thead><tr><th>序号</th><th>起始日</th><th>终止日</th><th>天数</th><th>幅度</th><th>主要原因</th></tr></thead>
    <tbody>{rows}</tbody></table></details>
</section>
<footer>口径：指数收盘价 close-to-close 反转 20% 确认牛熊；持续天数为自然日；P/E 只作估值注释，不参与判定。原因、估值与来源见完整报告。<br>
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
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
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
document.querySelectorAll('.hit').forEach(el => {
  const i = +el.dataset.i;
  el.addEventListener('mouseenter', () => {
    const d = DATA[i];
    document.querySelectorAll('.bar').forEach((b, k) => b.classList.toggle('hover', k % DATA.length === i));
    tip.innerHTML = `<b>${esc(d.seq)}${d.cur ? '（进行中）' : ''}</b><br>${esc(d.s)} → ${esc(d.e)}<br>` +
      `${d.d.toLocaleString()} 天 · ${pct(d.a)}` + (d.c ? `<br><span style="opacity:.75">${esc(d.c)}</span>` : '');
    tip.style.display = 'block';
  });
  el.addEventListener('mousemove', e => {
    tip.style.left = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8) + 'px';
    tip.style.top = (e.clientY + 14) + 'px';
  });
  el.addEventListener('mouseleave', () => {
    tip.style.display = 'none';
    document.querySelectorAll('.bar.hover').forEach(b => b.classList.remove('hover'));
  });
});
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


def href(target: Path, out: Path) -> str:
    return quote(os.path.relpath(target.resolve(), out.resolve().parent).replace(os.sep, "/"))


def run(argv: list[str]) -> Path:
    parser = argparse.ArgumentParser(
        description="Render a concise HTML page (status, tiles, cycle charts, Markdown link) "
                    "for one finished bull or bear cycle report.")
    parser.add_argument("--report", required=True,
                        help="monitor-index-cycle-{bull|bear}-{CODE}.md (stable name, updated in place)")
    parser.add_argument("--output", help="HTML path (default: the report path with .html, overwritten in place)")
    args = parser.parse_args(argv)

    report_path = Path(args.report)
    report = parse_report(report_path.read_text(encoding="utf-8"), kind_from_path(report_path))
    out = Path(args.output) if args.output else report_path.with_suffix(".html")
    sibling_md = sibling_report(report_path, report["kind"])
    sibling_href = href(sibling_md.with_suffix(".html"), out) if sibling_md.exists() else None
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_page(report, href(report_path, out), sibling_href), encoding="utf-8")
    return out


if __name__ == "__main__":
    try:
        print(run(sys.argv[1:]))
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"error: {exc}")

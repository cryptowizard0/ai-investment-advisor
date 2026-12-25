#!/usr/bin/env python3
"""Render a concise, chart-backed HTML dashboard for NH-NL breadth reports.

Reads finished Markdown reports (plain-language takeaways, state verdict,
two-sided triggers) plus the daily breadth CSV that build_nhnl.py writes with
--cache-dir, and emits one self-contained HTML page per report (inline SVG
charts, no network assets) that links back to the full Markdown report.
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

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_nhnl import (  # noqa: E402  (also puts the shared scripts on sys.path)
    RATIO_BULL_CONFIRM,
    RATIO_CAPITULATION,
    impulse,
)
from report_wording import require_clean  # noqa: E402

CHART_WEEKS = 52
STATE_ORDER = ["P0", "P1", "P2", "P3", "P4", "P5", "P6", "PX", "NEUTRAL"]
STATE_SHORT = {
    "P0": "宽度转熊预警", "P1": "宽度投降", "P2": "宽度生还", "P3": "宽度底背离",
    "P4": "宽度战术确认", "P5": "宽度牛市确认", "P6": "宽度回调", "PX": "宽度判定期",
    "NEUTRAL": "宽度中性",
}
# What each state says about the constituents; never what a reader should do about it.
STATE_MEANING = {
    "P0": "连续多周没有成分股创新高，新低开始出现",
    "P1": "大批成分股跌破 52 周低点，周比率触及投降线",
    "P2": "投降尖峰后新低减少、比率回正，还没有有效底背离",
    "P3": "价格创新低，但新低家数明显减少",
    "P4": "底背离之后，日线宽度第二次转强",
    "P5": "近 4 周内有大批成分股创 52 周新高",
    "P6": "26 周内有过宽度确认，当前从高位回落",
    "PX": "新高和新低都没有，方向未定",
    "NEUTRAL": "近期没有极端宽度读数",
}
# Status role (icon + color) per state; color never carries meaning alone.
STATE_STATUS = {
    "P0": "critical", "P1": "critical", "P2": "warning", "PX": "warning",
    "P3": "good", "P4": "good", "P5": "good", "P6": "good", "NEUTRAL": "neutral",
}
STATE_ICON = {
    "critical": "trend-down", "warning": "alert", "good": "trend-up",
    "neutral": "dash",
}
IMPULSE_TEXT = {"red": "红灯 · 动能向下", "green": "绿灯 · 动能向上", "blue": "蓝灯 · 方向不一"}
IMPULSE_NOTE = {"red": "EMA13 与 MACD 柱同时下行", "green": "EMA13 与 MACD 柱同时上行",
                "blue": "EMA13 与 MACD 柱没有同向"}
CODE_RE = re.compile(r"(?<![A-Za-z0-9])(P[0-6]|PX|NEUTRAL)(?![A-Za-z0-9])")
# Human override written as `{脚本CODE}（名义）— 实质为 {CODE} …`; state names such as
# PX's "P6/P0 判定期" also contain codes, so only this marker may change the state.
OVERRIDE_RE = re.compile(r"实质为\s*(P[0-6]|PX|NEUTRAL)(?![A-Za-z0-9])")


# ---------------------------------------------------------------- parsing

def _sections(text: str) -> dict[str, list[str]]:
    """Map each '## ' heading to the lines beneath it (until the next heading)."""
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return sections


def _find_section(sections: dict[str, list[str]], *keys: str) -> tuple[str, list[str]] | None:
    for heading, lines in sections.items():
        if any(key in heading for key in keys):
            return heading, lines
    return None


def _list_items(lines: list[str]) -> list[str]:
    """Top-level '1. ' or '- ' items, joining wrapped continuation lines."""
    items: list[str] = []
    for line in lines:
        match = re.match(r"^(?:\d+\.|[-*])\s+(.*)$", line)
        if match:
            items.append(match.group(1).strip())
        elif items and line.startswith("   ") and line.strip():
            items[-1] += line.strip()
    return items


def _split_headline(item: str) -> tuple[str, str]:
    """'**headline** detail' -> (headline, detail); else first sentence."""
    match = re.match(r"^\*\*(.+?)\*\*[：:]?\s*(.*)$", item)
    if match:
        return match.group(1).strip(), match.group(2).strip()
    head, sep, rest = item.partition("。")
    return head + sep, rest.strip()


def _first_sentence(text: str) -> str:
    head, sep, _ = text.partition("。")
    return head + sep


def split_takeaway(item: str) -> tuple[str, str]:
    """Headline + detail; a short bold label ('**红绿灯**：...') absorbs the
    first sentence so the headline is always a conclusion, not a topic."""
    head, detail = _split_headline(item)
    is_label = len(head) <= 6 and not head.endswith(("。", "！", "？"))
    if is_label and detail:
        first = _first_sentence(detail)
        head, detail = f"{head}：{first}", detail[len(first):].strip()
    return head, detail


def section_items(text: str, *keys: str) -> list[str]:
    """List items under the first '## ' heading containing any of ``keys`` (empty if absent)."""
    found = _find_section(_sections(text), *keys)
    return _list_items(found[1]) if found else []


def parse_report(text: str) -> dict:
    """Pull the pieces the dashboard shows from a finished NH-NL report."""
    title_match = re.search(r"^# (.+)$", text, re.M)
    title = title_match.group(1).strip() if title_match else "NH-NL 宽度状态"
    name = re.sub(r"\s*NH-NL.*$", "", title).strip() or title

    meta = {}
    for key in ("分析日期", "行情数据截至"):
        found = re.search(rf"{key}[：:]\s*([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}})", text)
        meta[key] = found.group(1) if found else ""
    universe = re.search(r"样本[：:][^\n]*?(\d+)\s*只", text)

    sections = _sections(text)
    takeaways_sec = _find_section(sections, "白话速读")
    if not takeaways_sec:
        raise ValueError("报告缺少『一分钟白话速读』小节，无法生成结论")
    takeaways = [split_takeaway(item) for item in _list_items(takeaways_sec[1])]
    if not takeaways:
        raise ValueError("『一分钟白话速读』小节没有编号或列表条目")

    state_sec = _find_section(sections, "状态判定")
    if not state_sec:
        raise ValueError("报告缺少『状态判定』小节")
    verdict = state_sec[0].split("状态判定", 1)[1].lstrip("：: ")
    leading = CODE_RE.search(verdict)
    if not leading:
        raise ValueError(f"状态判定标题里找不到状态代码：{state_sec[0]}")
    override = OVERRIDE_RE.search(verdict)
    state = override.group(1) if override else leading.group(1)

    triggers = []
    trigger_sec = _find_section(sections, "触发器")
    if trigger_sec:
        for item in _list_items(trigger_sec[1]):
            label, rest = _split_headline(item)
            triggers.append({"label": label, "text": _first_sentence(rest) or rest})

    return {
        "title": title,
        "name": name,
        "analysis_date": meta["分析日期"],
        "data_date": meta["行情数据截至"],
        "universe": int(universe.group(1)) if universe else None,
        "takeaways": takeaways,
        "verdict": verdict,
        "state": state,
        "nominal_state": leading.group(1) if state != leading.group(1) else None,
        "triggers": triggers[:3],
    }


def weekly_frame(daily: pd.DataFrame) -> pd.DataFrame:
    """Same weekly aggregation as build_nhnl.py's report table."""
    valid = daily.dropna(subset=["weekly_ratio"])
    weekly = pd.DataFrame({"ratio": valid["weekly_ratio"].resample("W-FRI").last()})
    weekly["nh"] = valid["nh"].resample("W-FRI").sum()
    weekly["nl"] = valid["nl"].resample("W-FRI").sum()
    if "index_close" in valid:
        weekly["close"] = valid["index_close"].resample("W-FRI").last()
    else:
        weekly["close"] = float("nan")
    return weekly.dropna(subset=["ratio"])


def build_panel(report_path: Path, breadth_path: Path) -> dict:
    report = parse_report(report_path.read_text(encoding="utf-8"))
    daily = pd.read_csv(breadth_path, index_col=0, parse_dates=True)
    missing = {"nh", "nl", "weekly_ratio"} - set(daily.columns)
    if missing:
        raise ValueError(f"{breadth_path} 缺少列：{sorted(missing)}")
    weekly = weekly_frame(daily)
    if weekly.empty:
        raise ValueError(f"{breadth_path} 没有可用的周线比率")

    n_universe = report["universe"] or int(daily["n_eligible"].max())
    panel = {**report, "n_universe": n_universe,
             "csv_last": str(weekly.index[-1].date()),
             "weeks": weekly.tail(CHART_WEEKS)}
    latest = weekly.iloc[-1]
    panel["latest"] = {"ratio": float(latest["ratio"]), "nh": int(latest["nh"]),
                       "nl": int(latest["nl"])}

    close = daily["index_close"].dropna() if "index_close" in daily else pd.Series(dtype=float)
    if len(close):
        hi52 = close.tail(252).max()
        panel["index"] = {
            "close": float(close.iloc[-1]),
            "off_high": float(close.iloc[-1] / hi52 - 1),
            "high": float(hi52),
            "high_date": str(close.tail(252).idxmax().date()),
            "weekly_impulse": str(impulse(close.resample("W-FRI").last().dropna()).iloc[-1]),
        }
    else:
        panel["index"] = None
    return panel


# ---------------------------------------------------------------- rendering

def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def inline_md(text: str) -> str:
    """Escape, then honour **bold** only."""
    return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", esc(text))


def icon(name: str, size: int = 18) -> str:
    paths = {
        "trend-down": '<polyline points="3,6 9,12 13,8 21,16"/><polyline points="15,16 21,16 21,10"/>',
        "trend-up": '<polyline points="3,18 9,12 13,16 21,8"/><polyline points="15,8 21,8 21,14"/>',
        "alert": '<path d="M12 3 L22 20 H2 Z"/><line x1="12" y1="10" x2="12" y2="14"/><circle cx="12" cy="17" r="0.6"/>',
        "dash": '<circle cx="12" cy="12" r="9"/><line x1="8" y1="12" x2="16" y2="12"/>',
        "doc": '<path d="M6 3 H14 L19 8 V21 H6 Z"/><polyline points="14,3 14,8 19,8"/><line x1="9" y1="13" x2="16" y2="13"/><line x1="9" y1="17" x2="16" y2="17"/>',
        "arrow-up": '<line x1="12" y1="19" x2="12" y2="5"/><polyline points="6,11 12,5 18,11"/>',
        "arrow-down": '<line x1="12" y1="5" x2="12" y2="19"/><polyline points="6,13 12,19 18,13"/>',
        "shield": '<path d="M12 3 L20 6 V12 C20 16.5 16.5 20 12 21 C7.5 20 4 16.5 4 12 V6 Z"/>',
        "flag": '<line x1="5" y1="21" x2="5" y2="4"/><path d="M5 4 H18 L15 8.5 L18 13 H5"/>',
        "check": '<circle cx="12" cy="12" r="9"/><polyline points="8.5,12.5 11,15 16,9.5"/>',
        "chart": '<polyline points="4,18 9,12 13,15 20,7"/><line x1="4" y1="20" x2="20" y2="20"/>',
    }
    return (f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" '
            f'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
            f'stroke-linejoin="round" aria-hidden="true">{paths[name]}</svg>')


def fmt_num(value: float, digits: int = 2) -> str:
    return f"{value:,.{digits}f}"


def fmt_signed(value: float, digits: int = 3) -> str:
    return f"{value:+.{digits}f}".replace("-", "−")


def nice_ticks(lo: float, hi: float, count: int = 4) -> list[float]:
    """Round tick values (1/2/2.5/5 x 10^k) covering [lo, hi]."""
    import math
    if hi <= lo:
        # Flat series (one weekly close, or all equal): widen so chart scales never divide by zero.
        pad = abs(lo) * 0.1 or 1.0
        lo, hi = lo - pad, hi + pad
    raw = (hi - lo) / max(count, 1)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks, v = [], start
    while v <= hi + step * 1e-9:
        ticks.append(round(v, 10))
        v += step
    if ticks[-1] < hi:
        ticks.append(round(v, 10))
    return ticks


def _x_positions(n: int, left: float, width: float) -> tuple[list[float], float]:
    step = width / max(n, 1)
    return [left + step * (i + 0.5) for i in range(n)], step


def _month_ticks(index: pd.DatetimeIndex, xs: list[float]) -> str:
    out, last_month = [], None
    for i, dt in enumerate(index):
        key = (dt.year, dt.month)
        if key != last_month and dt.month in (1, 4, 7, 10):
            label = f"{dt.year}-{dt.month:02d}" if dt.month == 1 or not out else f"{dt.month}月"
            out.append(f'<text class="tick" x="{xs[i]:.1f}" y="{{Y}}" text-anchor="middle">{label}</text>')
        last_month = key
    return "".join(out)


def _hits(slug: str, n: int, xs: list[float], step: float, top: float, height: float) -> str:
    return "".join(
        f'<rect class="hit" data-panel="{slug}" data-i="{i}" x="{x - step / 2:.1f}" '
        f'y="{top}" width="{step:.1f}" height="{height}"/>' for i, x in enumerate(xs))


def price_chart(slug: str, weeks: pd.DataFrame, index_info: dict | None) -> str:
    closes = weeks["close"]
    if closes.dropna().empty:
        return ""
    w, h, left, right, top, bottom = 720, 170, 56, 16, 14, 26
    xs, step = _x_positions(len(weeks), left, w - left - right)
    ticks_y = nice_ticks(float(closes.min()), float(closes.max()))
    lo, hi = ticks_y[0], ticks_y[-1]

    def y(v: float) -> float:
        return top + (hi - v) / (hi - lo) * (h - top - bottom)

    grid = []
    for v in ticks_y:
        grid.append(f'<line class="grid" x1="{left}" x2="{w - right}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                    f'<text class="tick" x="{left - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v:,.0f}</text>')
    pts = [f"{x:.1f},{y(v):.1f}" for x, v in zip(xs, closes) if pd.notna(v)]
    peak_i = int(closes.values.argmax())
    last_i = len(closes) - 1
    marks = (f'<circle class="price-dot" cx="{xs[peak_i]:.1f}" cy="{y(closes.iloc[peak_i]):.1f}" r="4"/>'
             f'<text class="annot" x="{xs[peak_i]:.1f}" y="{y(closes.iloc[peak_i]) - 9:.1f}" '
             f'text-anchor="middle">高点 {closes.iloc[peak_i]:,.0f}</text>'
             f'<circle class="price-dot" cx="{xs[last_i]:.1f}" cy="{y(closes.iloc[last_i]):.1f}" r="4"/>')
    ticks = _month_ticks(weeks.index, xs).replace("{Y}", str(h - 6))
    return (f'<figure class="chart"><figcaption>指数周收盘</figcaption>'
            f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="指数周收盘价折线图">'
            f'{"".join(grid)}<polyline class="price-line" points="{" ".join(pts)}"/>{marks}{ticks}'
            f'<line class="cursor" x1="0" x2="0" y1="{top}" y2="{h - bottom}" data-panel="{slug}"/>'
            f'{_hits(slug, len(weeks), xs, step, top, h - top - bottom)}</svg></figure>')


def ratio_chart(slug: str, weeks: pd.DataFrame, n_universe: int) -> str:
    ratios = weeks["ratio"]
    w, h, left, right, top, bottom = 720, 200, 56, 16, 14, 26
    xs, step = _x_positions(len(weeks), left, w - left - right)
    lo = min(float(ratios.min()), RATIO_CAPITULATION) - 0.15
    hi = max(float(ratios.max()), RATIO_BULL_CONFIRM) + 0.15

    def y(v: float) -> float:
        return top + (hi - v) / (hi - lo) * (h - top - bottom)

    zero = y(0.0)
    grid = "".join(
        f'<line class="grid" x1="{left}" x2="{w - right}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
        f'<text class="tick" x="{left - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v:g}</text>'
        for v in nice_ticks(lo, hi) if lo <= v <= hi and abs(v) > 1e-9)
    bar_w = max(step * 0.62, 1.5)
    bars = []
    for x, v in zip(xs, ratios):
        cls = "bar-pos" if v >= 0 else "bar-neg"
        y0, y1 = sorted((zero, y(v)))
        bars.append(f'<rect class="{cls}" x="{x - bar_w / 2:.1f}" y="{y0:.1f}" '
                    f'width="{bar_w:.1f}" height="{max(y1 - y0, 0.8):.1f}" rx="1.5"/>')
    lines = []
    for value, label in ((RATIO_BULL_CONFIRM, "宽度确认线"), (RATIO_CAPITULATION, "投降线")):
        count = value * n_universe
        lines.append(
            f'<line class="threshold" x1="{left}" x2="{w - right}" y1="{y(value):.1f}" y2="{y(value):.1f}"/>'
            f'<text class="annot" x="{w - right}" y="{y(value) - 5:.1f}" text-anchor="end">'
            f'{label} {fmt_signed(value)}（{fmt_signed(count, 0)} 家次）</text>')
    ticks = _month_ticks(weeks.index, xs).replace("{Y}", str(h - 6))
    return (f'<figure class="chart"><figcaption>周宽度比率（新高 − 新低，按样本数换算）</figcaption>'
            f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="周宽度比率柱状图，含投降线与宽度确认线">'
            f'{grid}<line class="axis" x1="{left}" x2="{w - right}" y1="{zero:.1f}" y2="{zero:.1f}"/>'
            f'<text class="tick" x="{left - 6}" y="{zero + 4:.1f}" text-anchor="end">0</text>'
            f'{"".join(lines)}{"".join(bars)}{ticks}'
            f'<line class="cursor" x1="0" x2="0" y1="{top}" y2="{h - bottom}" data-panel="{slug}"/>'
            f'{_hits(slug, len(weeks), xs, step, top, h - top - bottom)}</svg></figure>')


def ratio_meter(ratio: float) -> str:
    lo, hi = -1.0, 1.0
    pos = lambda v: (min(max(v, lo), hi) - lo) / (hi - lo) * 100  # noqa: E731
    return (f'<div class="meter" aria-hidden="true">'
            f'<span class="meter-zone neg" style="left:0;width:{pos(RATIO_CAPITULATION):.1f}%"></span>'
            f'<span class="meter-zone pos" style="left:{pos(RATIO_BULL_CONFIRM):.1f}%;right:0"></span>'
            f'<span class="meter-zero" style="left:50%"></span>'
            f'<span class="meter-needle" style="left:{pos(ratio):.1f}%"></span></div>'
            f'<div class="meter-legend"><span>投降 {fmt_signed(RATIO_CAPITULATION)}</span>'
            f'<span>确认 {fmt_signed(RATIO_BULL_CONFIRM)}</span></div>')


def render_panel(panel: dict, md_href: str, slug: str) -> str:
    state = panel["state"]
    status = STATE_STATUS.get(state, "neutral")
    chips = []
    for code in STATE_ORDER:
        cls = ["chip"]
        tag = ""
        if code == state:
            cls.append(f"current {STATE_STATUS[code]}")
        elif code == panel.get("nominal_state"):
            cls.append("nominal")
            tag = '<span class="chip-tag">脚本</span>'
        chips.append(f'<li class="{" ".join(cls)}" title="{esc(STATE_MEANING[code])}">'
                     f'<b>{code if code != "NEUTRAL" else "—"}</b>{STATE_SHORT[code]}{tag}</li>')

    tiles = []
    idx = panel.get("index")
    if idx:
        tiles.append(
            f'<div class="tile"><div class="tile-label">指数收盘</div>'
            f'<div class="tile-value">{fmt_num(idx["close"])}</div>'
            f'<div class="tile-sub">距 52 周高 <strong>{fmt_signed(idx["off_high"] * 100, 1)}%</strong>'
            f'（{idx["high_date"]}）</div></div>')
    latest = panel["latest"]
    tiles.append(
        f'<div class="tile"><div class="tile-label">本周数人头</div>'
        f'<div class="tile-value split"><span class="up">{icon("arrow-up", 16)}{latest["nh"]}</span>'
        f'<span class="down">{icon("arrow-down", 16)}{latest["nl"]}</span></div>'
        f'<div class="tile-sub">新高家次 / 新低家次（样本 {panel["n_universe"]} 只）</div></div>')
    tiles.append(
        f'<div class="tile"><div class="tile-label">周宽度比率</div>'
        f'<div class="tile-value">{fmt_signed(latest["ratio"])}</div>{ratio_meter(latest["ratio"])}</div>')
    if idx:
        light = idx["weekly_impulse"]
        tiles.append(
            f'<div class="tile"><div class="tile-label">周线红绿灯（Impulse）</div>'
            f'<div class="tile-value light"><span class="lamp {light}"></span>{IMPULSE_TEXT.get(light, light)}</div>'
            f'<div class="tile-sub">{IMPULSE_NOTE.get(light, "")}</div></div>')

    takeaways = []
    for i, (head, detail) in enumerate(panel["takeaways"], 1):
        body = (f'<details><summary>{inline_md(head)}</summary><p>{inline_md(detail)}</p></details>'
                if detail else f'<p class="solo">{inline_md(head)}</p>')
        takeaways.append(f'<li><span class="num">{i}</span>{body}</li>')

    triggers = []
    for trig in panel["triggers"]:
        kind = ("bad" if any(k in trig["label"] for k in ("恶化", "变坏")) else
                "good" if any(k in trig["label"] for k in ("修复", "变好")) else "clock")
        ic = {"bad": "shield", "good": "flag", "clock": "alert"}[kind]
        triggers.append(f'<div class="trigger {kind}"><div class="trigger-head">{icon(ic)}'
                        f'{inline_md(trig["label"])}</div><p>{inline_md(trig["text"])}</p></div>')

    weeks = panel["weeks"]
    table_rows = "".join(
        f'<tr><td>{dt.date()}</td><td>{int(r.nh)}</td><td>{int(r.nl)}</td>'
        f'<td>{fmt_signed(r.ratio)}</td><td>{"" if pd.isna(r.close) else fmt_num(r.close)}</td></tr>'
        for dt, r in weeks.tail(8).iloc[::-1].iterrows())

    verdict = re.sub(rf"^{state}\s*[—-]+\s*{STATE_SHORT[state]}\s*", "", panel["verdict"]) or panel["verdict"]
    nominal_note = ""
    if panel.get("nominal_state"):
        nominal_note = (f'<p class="nominal-note">脚本机械判定为 {panel["nominal_state"]}'
                        f'（{STATE_SHORT[panel["nominal_state"]]}），人工复核后按 {state} 处理。</p>')

    return f"""
<section class="panel" id="{slug}">
  <header class="panel-head">
    <div>
      <h1>{esc(panel["name"])}</h1>
      <p class="meta">分析 {esc(panel["analysis_date"])} · 数据截至 {esc(panel["data_date"] or panel["csv_last"])}</p>
    </div>
    <a class="md-link" href="{md_href}">{icon("doc")}查看完整报告</a>
  </header>
  <div class="verdict {status}">
    <div class="verdict-icon">{icon(STATE_ICON[status], 30)}</div>
    <div>
      <div class="verdict-title"><span class="code">{state}</span>{STATE_SHORT[state]}</div>
      <div class="verdict-sub">{inline_md(verdict)}</div>
      <div class="verdict-meaning">状态含义：{STATE_MEANING[state]}</div>
      {nominal_note}
    </div>
  </div>
  <ol class="chips" aria-label="状态机位置">{"".join(chips)}</ol>
  <div class="tiles">{"".join(tiles)}</div>
  <h3>一分钟结论</h3>
  <ol class="takeaways">{"".join(takeaways)}</ol>
  <h3>近一年走势</h3>
  <div class="charts">{price_chart(slug, weeks, idx)}{ratio_chart(slug, weeks, panel["n_universe"])}</div>
  {f'<h3>接下来盯什么</h3><div class="triggers">{"".join(triggers)}</div>' if triggers else ""}
  <details class="table-view"><summary>近 8 周数据表</summary>
    <table><thead><tr><th>周</th><th>周新高</th><th>周新低</th><th>比率</th><th>指数收盘</th></tr></thead>
    <tbody>{table_rows}</tbody></table></details>
</section>"""


def chart_data(panel: dict) -> list[dict]:
    return [{"w": str(dt.date()), "nh": int(r.nh), "nl": int(r.nl),
             "r": round(float(r.ratio), 3),
             "c": None if pd.isna(r.close) else round(float(r.close), 2)}
            for dt, r in panel["weeks"].iterrows()]


CSS = """
:root{color-scheme:light;--bg:#f6f6f4;--surface:#ffffff;--text:#191919;--muted:#666666;--line:#e3e3e0;
--pos:#257de0;--neg:#ec4647;--price:#4a4a4a;--good:#0aac23;--good-ink:#006c10;--warning:#fbb315;--warn-ink:#8a5a00;
--critical:#dc3c3d;--crit-ink:#b42324;--neutral:#8a8a8a;--blue-lamp:#257de0}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#111111;--surface:#191919;--text:#efefef;--muted:#9c9c9c;
--line:#2e2e2e;--pos:#338ced;--neg:#eb6263;--price:#cfcfcf;--good-ink:#3ccf55;--warn-ink:#fbb315;--crit-ink:#f07071;--blue-lamp:#338ced}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Segoe UI",sans-serif}
main{max-width:1080px;margin:0 auto;padding:28px 20px 48px}
.eyebrow{margin:0;color:var(--muted);font-size:13px}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:22px;margin-top:12px}
.panel-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.panel-head h1{margin:0;font-size:22px}.meta{margin:2px 0 0;color:var(--muted);font-size:13px}
.md-link{display:inline-flex;align-items:center;gap:6px;padding:7px 12px;border-radius:8px;border:1px solid var(--line);
color:var(--text);text-decoration:none;font-size:14px;white-space:nowrap}.md-link:hover{border-color:var(--pos);color:var(--pos)}
.icon{flex:none;vertical-align:-3px}
.verdict{display:flex;gap:14px;margin:18px 0 12px;padding:14px 16px;border-radius:12px;border-left:5px solid var(--neutral);background:color-mix(in srgb,var(--neutral) 9%,transparent)}
.verdict.critical{border-color:var(--critical);background:color-mix(in srgb,var(--critical) 9%,transparent)}
.verdict.warning{border-color:var(--warning);background:color-mix(in srgb,var(--warning) 12%,transparent)}
.verdict.good{border-color:var(--good);background:color-mix(in srgb,var(--good) 9%,transparent)}
.verdict-icon{color:var(--muted)}.critical .verdict-icon{color:var(--crit-ink)}.warning .verdict-icon{color:var(--warn-ink)}.good .verdict-icon{color:var(--good-ink)}
.verdict-title{font-size:20px;font-weight:650}.verdict-title .code{display:inline-block;margin-right:8px;padding:0 8px;border-radius:6px;background:var(--text);color:var(--surface);font-size:16px}
.verdict-sub{color:var(--muted);font-size:14px}.verdict-meaning{margin-top:4px;font-weight:600}
.nominal-note{margin:4px 0 0;font-size:13px;color:var(--muted)}
.chips{display:flex;flex-wrap:wrap;gap:6px;padding:0;margin:0 0 16px;list-style:none}
.chip{display:flex;gap:5px;align-items:center;padding:3px 10px;border-radius:999px;border:1px solid var(--line);color:var(--muted);font-size:13px}
.chip b{font-weight:650}.chip.current{color:var(--text);border-width:2px;font-weight:600}
.chip.current.critical{border-color:var(--critical)}.chip.current.warning{border-color:var(--warning)}.chip.current.good{border-color:var(--good)}.chip.current.neutral{border-color:var(--text)}
.chip.nominal{border-style:dashed;color:var(--text)}.chip-tag{font-size:11px;padding:0 5px;border-radius:4px;background:var(--line)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.tile{padding:12px 14px;border:1px solid var(--line);border-radius:10px}
.tile-label{font-size:13px;color:var(--muted)}.tile-value{font-size:26px;font-weight:650;line-height:1.3}
.tile-sub{font-size:13px;color:var(--muted)}.tile-sub strong{color:var(--text)}
.tile-value.split{display:flex;gap:18px}.tile-value .up{color:var(--good-ink)}.tile-value .down{color:var(--crit-ink)}
.tile-value.light{display:flex;align-items:center;gap:10px;font-size:18px;min-height:34px}
.lamp{width:18px;height:18px;border-radius:50%;background:var(--neutral)}
.lamp.red{background:var(--critical)}.lamp.green{background:var(--good)}.lamp.blue{background:var(--blue-lamp)}
.meter{position:relative;height:8px;margin:10px 0 4px;border-radius:4px;background:var(--line)}
.meter-zone{position:absolute;top:0;bottom:0;border-radius:4px}.meter-zone.neg{background:color-mix(in srgb,var(--neg) 45%,transparent)}
.meter-zone.pos{background:color-mix(in srgb,var(--pos) 45%,transparent)}
.meter-zero{position:absolute;top:-3px;bottom:-3px;width:1px;background:var(--muted)}
.meter-needle{position:absolute;top:-5px;width:4px;height:18px;margin-left:-2px;border-radius:2px;background:var(--text)}
.meter-legend{display:flex;justify-content:space-between;font-size:12px;color:var(--muted)}
h3{font-size:16px;margin:22px 0 10px}
.takeaways{list-style:none;padding:0;margin:0;display:grid;gap:8px}
.takeaways li{display:flex;gap:10px;align-items:flex-start}
.num{flex:none;width:22px;height:22px;border-radius:50%;background:var(--text);color:var(--surface);font-size:12px;
display:flex;align-items:center;justify-content:center;margin-top:2px}
.takeaways details,.takeaways .solo{flex:1;margin:0}
.takeaways summary{cursor:pointer;font-weight:600}.takeaways details p{margin:4px 0 0;color:var(--muted);font-size:14px}
.charts{display:grid;gap:6px}.chart{margin:0}.chart figcaption{font-size:13px;color:var(--muted);margin-bottom:2px}
.chart svg{width:100%;height:auto;display:block;overflow:visible}
.grid{stroke:var(--line);stroke-width:1}.axis{stroke:var(--muted);stroke-width:1}
.tick{fill:var(--muted);font-size:11px;font-variant-numeric:tabular-nums}.annot{fill:var(--text);font-size:11px}
.threshold{stroke:var(--muted);stroke-width:1;stroke-dasharray:4 4}
.price-line{fill:none;stroke:var(--price);stroke-width:2;stroke-linejoin:round}
.price-dot{fill:var(--price);stroke:var(--surface);stroke-width:2}
.bar-pos{fill:var(--pos)}.bar-neg{fill:var(--neg)}
.hit{fill:transparent;cursor:crosshair}.cursor{stroke:var(--text);stroke-width:1;opacity:0;pointer-events:none}
.triggers{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}
.trigger{padding:12px 14px;border-radius:10px;border:1px solid var(--line)}
.trigger-head{display:flex;align-items:center;gap:6px;font-weight:650}
.trigger.bad .trigger-head{color:var(--crit-ink)}.trigger.good .trigger-head{color:var(--good-ink)}.trigger.clock .trigger-head{color:var(--warn-ink)}
.trigger p{margin:6px 0 0;font-size:14px}
.table-view{margin-top:16px;font-size:14px}.table-view summary{cursor:pointer;color:var(--muted)}
table{border-collapse:collapse;margin-top:8px;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:5px 8px;border-bottom:1px solid var(--line);text-align:right}th:first-child,td:first-child{text-align:left}
th{color:var(--muted);font-weight:500}
#tip{position:fixed;pointer-events:none;z-index:9;display:none;padding:8px 10px;border-radius:8px;background:var(--surface);
border:1px solid var(--line);box-shadow:0 4px 16px rgba(0,0,0,.14);font-size:13px;line-height:1.5;font-variant-numeric:tabular-nums}
footer{margin-top:28px;color:var(--muted);font-size:13px}
@media (max-width:640px){.panel{padding:16px}.panel-head{flex-direction:column}}
"""

JS = """
const DATA = JSON.parse(document.getElementById('nhnl-data').textContent);
const tip = document.getElementById('tip');
const fmt = v => (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(3);
document.querySelectorAll('.hit').forEach(el => {
  el.addEventListener('mouseenter', () => {
    const p = el.dataset.panel, d = DATA[p][+el.dataset.i];
    const x = +el.getAttribute('x') + +el.getAttribute('width') / 2;
    document.querySelectorAll(`.cursor[data-panel="${p}"]`).forEach(c => {
      c.setAttribute('x1', x); c.setAttribute('x2', x); c.style.opacity = .35; });
    tip.innerHTML = `<b>${d.w} 当周</b><br>新高 ${d.nh} · 新低 ${d.nl}<br>比率 ${fmt(d.r)}` +
      (d.c === null ? '' : `<br>指数 ${d.c.toLocaleString()}`);
    tip.style.display = 'block';
  });
  el.addEventListener('mousemove', e => {
    const w = tip.offsetWidth;
    tip.style.left = Math.min(e.clientX + 14, innerWidth - w - 8) + 'px';
    tip.style.top = (e.clientY + 14) + 'px';
  });
  el.addEventListener('mouseleave', () => {
    tip.style.display = 'none';
    document.querySelectorAll('.cursor').forEach(c => c.style.opacity = 0);
  });
});
"""


def render_page(panel: dict, md_href: str) -> str:
    slug = "p0"
    payload = json.dumps({slug: chart_data(panel)}, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(panel["name"])} NH-NL 宽度速览 {esc(panel["analysis_date"])}</title>
<style>{CSS}</style></head>
<body><main>
<p class="eyebrow">NH-NL 宽度状态速览 · 数人头看底部：每周有多少成分股创一年新高、多少创一年新低</p>
{render_panel(panel, md_href, slug)}
<footer>口径：252 日新高/新低，周线 = 日值 5 日滚动求和；阈值按样本数等比换算，为操作化取值。细节、人工复核与历史回顾见完整报告。<br>
本报告为成分股宽度状态判读（辅助 monitor-index-cycle 观察顶底拐点，不等同于指数价格牛熊判定），不构成投资建议。</footer>
</main><div id="tip" role="tooltip"></div>
<script type="application/json" id="nhnl-data">{payload}</script>
<script>{JS}</script></body></html>
"""


# ---------------------------------------------------------------- cli

def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    n = 1
    while True:
        candidate = path.with_name(f"{path.stem}({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


def run(argv: list[str]) -> Path:
    parser = argparse.ArgumentParser(
        description="Render a concise HTML dashboard (charts + takeaways + Markdown link) "
                    "from one finished NH-NL report and its build_nhnl.py breadth CSV.")
    parser.add_argument("--report", required=True, help="finished Markdown report")
    parser.add_argument("--breadth", required=True,
                        help="nhnl_daily_{CODE}.csv written by build_nhnl.py --cache-dir")
    parser.add_argument("--output", help="HTML path (default: the report path with .html; "
                                         "existing files get a (1) suffix)")
    args = parser.parse_args(argv)

    report = Path(args.report)
    out = unique_path(Path(args.output) if args.output else report.with_suffix(".html"))
    panel = build_panel(report, Path(args.breadth))
    rel = os.path.relpath(report.resolve(), out.resolve().parent)
    page = render_page(panel, quote(rel.replace(os.sep, "/")))
    require_clean(report.read_text(encoding="utf-8"), report.name)
    require_clean(page, out.name)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return out


if __name__ == "__main__":
    try:
        print(run(sys.argv[1:]))
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"error: {exc}")

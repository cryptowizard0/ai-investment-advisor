#!/usr/bin/env python3
"""Build the weekly GPU rental report: Markdown, one plain-language HTML page, JSON snapshot.

Every price, change and ratio is computed from the cache. The agent supplies only
sourced facts and context through a notes JSON (see assets/notes-template.json), which is
checked for length, sources and wording: the report states readings, never a market view.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "market-data-router" / "scripts"))
import gpu_rental as gr  # noqa: E402
from report_wording import WordingError, require_clean  # noqa: E402

DEFAULT_OUT = Path("output/monitor")
PREFIX = "monitor-gpu-rental"
MAX_HAN = 40
STALE_DAYS = 3
TRENDS = {"up": "四周上涨", "flat": "四周横盘", "down": "四周下跌", None: "数据不足"}
PREMIUM = "H200 大内存溢价"
READINGS = {"H100 租金": "H100", "B200 租金": "B200", PREMIUM: "H200"}
LIGHTS = {"偏紧": "up", "中性": "flat", "转松": "down"}
ARROWS = {"up": "▲", "down": "▼", "flat": "→", None: "·"}
STATES = {
    "tight": ("算力偏紧", "多数显卡租金四周在涨", "up"),
    "loose": ("算力转松", "多数显卡租金四周在跌", "down"),
    "steady": ("租金平稳", "多数显卡租金四周变化不大", "flat"),
    "mixed": ("涨跌分化", "不同显卡走势不一致", "flat"),
    "split": ("信号打架", "两家指数的方向相反，暂不判断方向", "warn"),
    "unknown": ("数据不足", "历史读数不够，暂不判断方向", "flat"),
}
CHANGE_TEXT = {"首次": "首次判断", "不变": "较上期不变", "上调": "较上期上调", "下调": "较上期下调"}
AGREE = {"same": "一致", "partial": "基本一致", "opposite": "方向相反", "unknown": "无法比较"}
READING_NOTE = "走势按固定规则由四周涨跌算出，只描述已经发生的变化，不预测价格。"
DISCLAIMER = "租金指数是报价或成交的统计值，不等于你能租到的价格。本页仅供研究参考，不构成投资建议。"


# --------------------------------------------------------------------- notes

def han_count(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", text))


class NotesChecker:
    """Collects every problem at once, so the agent can fix the notes in one pass."""

    def __init__(self, notes: dict[str, Any]) -> None:
        self.notes = notes
        self.errors: list[str] = []

    def text(self, value: Any, where: str, limit: int | None = MAX_HAN) -> None:
        if not isinstance(value, str) or not value.strip():
            self.errors.append(f"{where}：不能为空")
        elif limit and han_count(value) > limit:
            self.errors.append(f"{where}：{han_count(value)} 个汉字，超过 {limit} 个，细节请放 detail")

    def rows(self, key: str, low: int, high: int) -> list[dict[str, Any]]:
        value = self.notes.get(key)
        if not isinstance(value, list) or not low <= len(value) <= high:
            self.errors.append(f"{key}：需要 {low}–{high} 条")
            return []
        bad = [i for i, row in enumerate(value, 1) if not isinstance(row, dict)]
        self.errors.extend(f"{key} 第 {i} 条：必须是对象" for i in bad)
        return [] if bad else value

    def url(self, row: dict[str, Any], where: str) -> None:
        if not re.match(r"https?://\S+$", str(row.get("url", ""))):
            self.errors.append(f"{where}：缺少有效的来源链接 url")

    def day(self, value: Any, where: str) -> None:
        try:
            gr.parse_day(value)
        except ValueError:
            self.errors.append(f"{where}：日期要写成 YYYY-MM-DD")

    def points(self) -> None:
        for i, row in enumerate(self.rows("points", 3, 5), 1):
            self.text(row.get("text"), f"points 第 {i} 条")
            if row.get("detail"):
                self.text(row["detail"], f"points 第 {i} 条 detail", 300)

    def watch(self) -> None:
        watch = self.notes.get("watch")
        if not isinstance(watch, list) or len(watch) != 3:
            self.errors.append("watch：需要正好 3 条")
            return
        for i, item in enumerate(watch, 1):
            self.text(item, f"watch 第 {i} 条")

    def sources_and_missing(self) -> None:
        for i, row in enumerate(self.rows("sources", 0, 12) if "sources" in self.notes else [], 1):
            self.text(row.get("title"), f"sources 第 {i} 条", None)
            self.url(row, f"sources 第 {i} 条")
        missing = self.notes.get("missing", [])
        if not isinstance(missing, list) or not all(isinstance(m, str) for m in missing):
            self.errors.append("missing：必须是文字列表")


def validate_notes(notes: dict[str, Any]) -> list[str]:
    check = NotesChecker(notes)
    errors, text, rows, url, day = check.errors, check.text, check.rows, check.url, check.day
    day(notes.get("analysis_date"), "analysis_date")
    text(notes.get("headline"), "headline")
    check.points()
    seen = [row.get("target") for row in rows("readings", 1, len(READINGS))]
    if len(set(map(str, seen))) != len(seen) or not set(map(str, seen)) <= READINGS.keys():
        errors.append(f"readings target：只能是 {'、'.join(READINGS)}，且不能重复")
    for i, row in enumerate(notes["readings"] if seen else [], 1):
        text(row.get("fact"), f"readings 第 {i} 条 fact")
    for i, row in enumerate(rows("forecasts", 0, 3) if "forecasts" in notes else [], 1):
        where = f"forecasts 第 {i} 条"
        for key in ("fact", "source", "change_if"):
            text(row.get(key), f"{where} {key}")
        day(row.get("date"), where)
        url(row, where)
    for i, row in enumerate(rows("signals", 2, 5), 1):
        where = f"signals 第 {i} 条"
        for key in ("name", "reading", "meaning"):
            text(row.get(key), f"{where} {key}")
        if row.get("light") not in LIGHTS:
            errors.append(f"{where} light：只能是 {'、'.join(LIGHTS)}")
        day(row.get("date"), where)
        url(row, where)
    check.watch()
    for i, row in enumerate(rows("quotes", 0, 12) if "quotes" in notes else [], 1):
        where = f"quotes 第 {i} 条"
        text(row.get("basis"), where)
        text(row.get("gpu"), where)
        if isinstance(row.get("price"), bool) or not isinstance(row.get("price"), (int, float)):
            errors.append(f"{where} price：必须是数字")
        day(row.get("date"), where)
        url(row, where)
    check.sources_and_missing()
    return errors


def verdict_views(snap: dict[str, Any]) -> dict[str, str]:
    return {row["target"]: row["view"] for row in snap["notes"]["verdicts"]}


def previous_views(
    out_dir: Path, analysis_date: str, prefix: str = PREFIX,
    extract: Callable[[dict[str, Any]], dict[str, Any]] = verdict_views,
) -> tuple[str | None, dict[str, Any]]:
    """What ``extract`` reads from the newest snapshot of an earlier day (highest revision wins)."""
    best: tuple[str, int] | None = None
    views: dict[str, Any] = {}
    for path in out_dir.glob(f"{prefix}-*.json"):
        match = re.fullmatch(rf"{prefix}-(\d{{4}}-\d\d-\d\d)(?:\((\d+)\))?", path.stem)
        if not match or match[1] >= analysis_date:
            continue
        rank = (match[1], int(match[2] or 0))
        if best and rank <= best:
            continue
        try:
            found = extract(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError):
            print(f"跳过无法读取的旧快照：{path}", file=sys.stderr)
            continue
        best, views = rank, found
    return (best[0] if best else None), views


def view_change(view: str, previous: str | None, views: dict[str, int]) -> str:
    if previous not in views:
        return "首次"
    delta = views[view] - views[previous]
    return "上调" if delta > 0 else "下调" if delta < 0 else "不变"


# ---------------------------------------------------------------- formatting

def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def bold(text: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc(text))


def signed(value: float | None, digits: int = 1) -> str:
    if value is None:
        return "暂无"
    rounded = round(value, digits)
    return "0%" if rounded == 0 else f"{rounded:+.{digits}f}%".replace("-", "−")


def usd(value: float | None) -> str:
    return "—" if value is None else f"${value:.2f}"


def cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def state_text(summary: dict[str, Any]) -> tuple[str, str, str]:
    label, meaning, tone = STATES[summary["state"]["code"]]
    if summary["state"]["stalled"]:
        code = summary["state"]["code"]
        meaning += "，但本周没有再涨" if code == "tight" else "，但本周没有再跌"
    return label, meaning, tone


def reading_rows(summary: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Reading, four-week change and trend of each fixed target, all computed from the cache."""
    gpus = {g["gpu"]: g for g in summary["gpus"]}
    rows: dict[str, dict[str, Any]] = {}
    for target, name in READINGS.items():
        if name not in gpus:
            continue
        gpu = gpus[name]
        if target != PREMIUM:
            rows[target] = {"value": usd(gpu["price"]), "month": signed(gpu["month"]), "trend": gpu["trend"]}
            continue
        now, base = summary["ratios"]["h200_premium"], gpus.get("H100")
        if now is None:
            continue
        change = None
        # Ornn changes compare 7-day means, which cannot be undone into a price four weeks ago.
        if summary["primary"] == "silicondata" and None not in (gpu["month"], base["month"]):
            before = (gpu["price"] / (1 + gpu["month"] / 100)) / (base["price"] / (1 + base["month"] / 100))
            change = now - (before - 1) * 100
        points = "暂无" if change is None else f"{change:+.1f} 个百分点".replace("-", "−")
        rows[target] = {"value": f"比 H100 贵 {now:.0f}%" if now >= 0 else f"比 H100 便宜 {-now:.0f}%",
                        "month": points, "trend": gr.direction(change, gr.TREND_FLAT)}
    return rows


def change_rule(target: str, trend: str | None) -> str:
    """The fixed rule that would move this reading to another trend label."""
    limit = f"{gr.TREND_FLAT:g} 个百分点" if target == PREMIUM else f"{gr.TREND_FLAT:g}%"
    if trend == "up":
        return f"四周涨幅低于 {limit}，改为横盘"
    if trend == "down":
        return f"四周跌幅低于 {limit}，改为横盘"
    if trend == "flat":
        return f"四周涨幅达到 {limit}，改为上涨；跌幅达到 {limit}，改为下跌"
    return "四周数据补齐后再判断"


def trend_history(trend: str | None, previous: dict[str, Any], target: str) -> str:
    if target not in previous:
        return "首次记录"
    return "与上期相同" if previous[target] == trend else f"上期为{TRENDS[previous[target]]}"


def ratio_lines(summary: dict[str, Any]) -> list[tuple[str, str]]:
    r = summary["ratios"]
    lines = []
    if r["b200_h100"]:
        lines.append(("B200 是 H100 的几倍", f"{r['b200_h100']:.2f} 倍"))
    if r["h200_premium"] is not None:
        lines.append(("H200 比 H100 贵多少（大内存溢价）", signed(r["h200_premium"], 0)))
    if r["hyperscaler_h100"]:
        lines.append(("大云厂商的 H100 是新云的几倍", f"{r['hyperscaler_h100']:.2f} 倍"))
    return lines


def rule_lines() -> list[str]:
    return [
        "单位是美元 / GPU·小时；主指数是新云（非大云厂商）口径。",
        f"四周涨跌在 ±{gr.TREND_FLAT:g}% 以内算横盘，一周涨跌在 ±{gr.WEEK_FLAT:g}% 以内算持平；溢价按百分点算。",
        "Ornn 单日常跳动数个百分点，所以用 7 日均值比较涨跌；价格列仍是当日结算价。",
        "两家指数的样本和算法不同，只比较方向，不拼接、不平均。",
        f"至少 {gr.MAJORITY} 张卡同向才给市场方向；有 {gr.SPLIT_MIN} 张卡两家方向相反，就判为「信号打架」。",
        "这些界线是为了滤掉噪音设的经验值，没有经过历史回测。",
    ]


# ------------------------------------------------------------------ markdown

def render_markdown(summary: dict[str, Any], notes: dict[str, Any], readings: list[dict[str, Any]],
                    stale: str | None, html_name: str) -> str:
    label, meaning, _ = state_text(summary)
    main, check = gr.SOURCES[summary["primary"]], gr.SOURCES[summary["check"]]
    out = [
        f"# 算力监控：GPU 租金周报（{notes['analysis_date']}）", "",
        f"> 数据截至 {summary['as_of']} ｜ [网页版]({quote(html_name)})", "",
        f"**{label}**：{meaning}。", "", f"**{notes['headline'].replace('**', '')}**", "",
    ]
    if stale:
        out += [f"> ⚠️ {stale}", ""]
    out += ["## 一、本周要点", ""]
    for i, p in enumerate(notes["points"], 1):
        out.append(f"{i}. {p['text']}")
        if p.get("detail"):
            out.append(f"   - {p['detail']}")
    out += ["", "## 二、租金读数", "",
            f"| 显卡 | {main} | 一周 | 四周 | 一年前后对照 | {check} | {check} 四周 | 两家方向 |",
            "|---|---:|---:|---:|---|---:|---:|---|"]
    for g in summary["gpus"]:
        year = (f"{signed(g['year']['change'], 0)}（{g['year']['date']} 为 {usd(g['year']['price'])}）"
                if g["year"] else "—")
        out.append(f"| {g['gpu']} | {usd(g['price'])} | {signed(g['week'])} | {signed(g['month'])} | {year} | "
                   f"{usd(g['check_price'])} | {signed(g['check_month'])} | {AGREE[g['agreement']]} |")
    if ratios := ratio_lines(summary):
        out += ["", "| 比价 | 当前 |", "|---|---:|", *[f"| {k} | {v} |" for k, v in ratios]]
    out += ["", "## 三、当前读数与改判条件", "", READING_NOTE, "",
            "| 标的 | 当前读数 | 近四周变化 | 走势 | 较上期 | 说明 | 改判条件 |", "|---|---|---|---|---|---|---|"]
    for r in readings:
        out.append("| " + " | ".join(cell(r[k]) for k in (
            "target", "value", "month", "label", "change", "fact", "rule")) + " |")
    if notes.get("forecasts"):
        out += ["", "第三方预测（只转述，不代表本报告的判断）：", "", "| 内容 | 出处 | 日期 | 会让这条不再成立的情况 |", "|---|---|---|---|"]
        out += [f"| {cell(f['fact'])} | [{cell(f['source'])}]({f['url']}) | {f['date']} | {cell(f['change_if'])} |"
                for f in notes["forecasts"]]
    out += ["", "## 四、领先指标", "", "| 指标 | 最新 | 怎么读 | 信号 | 日期 | 来源 |", "|---|---|---|---|---|---|"]
    for s in notes["signals"]:
        out.append(f"| {cell(s['name'])} | {cell(s['reading'])} | {cell(s['meaning'])} | {s['light']} | "
                   f"{s['date']} | [链接]({s['url']}) |")
    out += ["", "## 五、下周盯三件事", "", *[f"{i}. {w}" for i, w in enumerate(notes["watch"], 1)]]
    if notes.get("quotes"):
        out += ["", "## 六、其他口径报价", "", "口径各不相同，只看量级，不参与上面的判断。", "",
                "| 显卡 | 口径 | 价格 | 日期 | 来源 |", "|---|---|---:|---|---|"]
        out += [f"| {cell(q['gpu'])} | {cell(q['basis'])} | {usd(q['price'])} | {q['date']} | [链接]({q['url']}) |"
                for q in notes["quotes"]]
    out += ["", "## 口径与来源", "", *[f"- {line}" for line in rule_lines()],
            f"- [{gr.SOURCES['silicondata']} 指数]({gr.SD_BASE})、[{gr.SOURCES['ornn']} OCPI](https://data.ornn.com/preview)"]
    out += [f"- [{cell(s['title'])}]({s['url']})" for s in notes.get("sources", [])]
    if notes.get("missing"):
        out.append(f"- 本周没抓到：{'；'.join(notes['missing'])}")
    out += ["", f"*{DISCLAIMER}*", ""]
    return "\n".join(out)


# ---------------------------------------------------------------------- html

def tone_span(value: float | None, flat: float) -> str:
    tone = gr.direction(value, flat)
    return f'<span class="{tone or "na"}">{ARROWS[tone]} {signed(value)}</span>'


def numbered(items: list[tuple[str, str | None]]) -> str:
    return "".join(
        f'<li><span class="num">{i}</span><div><div class="tk-head">{bold(text)}</div>'
        + (f"<details><summary>展开细节</summary><p>{bold(detail)}</p></details>" if detail else "")
        + "</div></li>" for i, (text, detail) in enumerate(items, 1))


def icon(name: str, size: int) -> str:
    paths = {
        "up": '<polyline points="3,18 9,12 13,16 21,8"/><polyline points="15,8 21,8 21,14"/>',
        "down": '<polyline points="3,6 9,12 13,8 21,16"/><polyline points="15,16 21,16 21,10"/>',
        "warn": '<path d="M12 3 L22 20 H2 Z"/><line x1="12" y1="10" x2="12" y2="14"/><circle cx="12" cy="17" r="0.6"/>',
        "flat": '<circle cx="12" cy="12" r="9"/><line x1="8" y1="12" x2="16" y2="12"/>',
        "doc": '<path d="M6 3 H14 L19 8 V21 H6 Z"/><polyline points="14,3 14,8 19,8"/>'
               '<line x1="9" y1="13" x2="16" y2="13"/><line x1="9" y1="17" x2="16" y2="17"/>',
    }
    return (f'<svg class="icon" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
            f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{paths[name]}</svg>')


def render_html(summary: dict[str, Any], notes: dict[str, Any], readings: list[dict[str, Any]],
                stale: str | None, md_name: str) -> str:
    label, meaning, tone = state_text(summary)
    main, check = gr.SOURCES[summary["primary"]], gr.SOURCES[summary["check"]]

    tiles = []
    for g in summary["gpus"]:
        year = (f'<div class="sub">比 {g["year"]["date"][:7].replace("-", " 年 ")} 月 '
                f'<b>{signed(g["year"]["change"], 0)}</b></div>' if g["year"] else "")
        tiles.append(
            f'<div class="tile"><div class="tile-name">{g["gpu"]}</div>'
            f'<div class="price">{usd(g["price"])}</div>'
            f'<dl><dt>本周</dt><dd>{tone_span(g["week"], gr.WEEK_FLAT)}</dd>'
            f'<dt>四周</dt><dd>{tone_span(g["month"], gr.TREND_FLAT)}</dd>'
            f'<dt>{check} 四周</dt><dd>{tone_span(g["check_month"], gr.TREND_FLAT)}</dd></dl>{year}</div>')

    points = numbered([(p["text"], p.get("detail")) for p in notes["points"]])

    cards = "".join(
        f'<div class="card"><div class="card-head"><span>{esc(r["target"])}</span>'
        f'<span class="pill {r["trend"] or "flat"}">{ARROWS[r["trend"]]} {r["label"]}</span></div>'
        f'<div class="range">{esc(r["value"])}<small>近四周 {esc(r["month"])} · {esc(r["change"])}</small></div>'
        f'<p>{bold(r["fact"])}</p><p class="hint">改判条件：{esc(r["rule"])}</p></div>' for r in readings)
    cards += "".join(
        f'<div class="card"><div class="card-head"><span>第三方预测</span><span class="pill">只转述</span></div>'
        f'<p>{bold(f["fact"])}</p><p class="hint">出处：<a href="{esc(f["url"])}" target="_blank" rel="noopener">'
        f'{esc(f["source"])}</a>，{f["date"]}<br>会让这条不再成立的情况：{bold(f["change_if"])}</p></div>'
        for f in notes.get("forecasts", []))

    signals = "".join(
        f'<li><span class="pill {LIGHTS[s["light"]]}">{ARROWS[LIGHTS[s["light"]]]} {s["light"]}</span>'
        f'<div><b>{esc(s["name"])}</b>：{bold(s["reading"])}<small>{bold(s["meaning"])} · '
        f'<a href="{esc(s["url"])}" target="_blank" rel="noopener">{s["date"]}</a></small></div></li>'
        for s in notes["signals"])

    price_rows = "".join(
        f'<tr><td>{g["gpu"]}</td><td>{usd(g["price"])}</td><td>{signed(g["month"])}</td>'
        f'<td>{usd(g["check_price"])}</td><td>{signed(g["check_month"])}</td><td>{AGREE[g["agreement"]]}</td></tr>'
        for g in summary["gpus"])
    ratio_rows = "".join(f"<li>{esc(k)}：<b>{v}</b></li>" for k, v in ratio_lines(summary))
    quote_rows = "".join(
        f'<tr><td>{esc(q["gpu"])}</td><td>{esc(q["basis"])}</td><td>{usd(q["price"])}</td>'
        f'<td><a href="{esc(q["url"])}" target="_blank" rel="noopener">{q["date"]}</a></td></tr>'
        for q in notes.get("quotes", []))
    quotes = (f'<h4>其他口径报价</h4><p>口径各不相同，只看量级。</p><div class="scroll"><table><thead><tr><th>显卡</th>'
              f'<th>口径</th><th>价格</th><th>日期</th></tr></thead><tbody>{quote_rows}</tbody></table></div>'
              if quote_rows else "")
    sources = "".join(f'<li><a href="{esc(s["url"])}" target="_blank" rel="noopener">{esc(s["title"])}</a></li>'
                      for s in notes.get("sources", []))
    missing = f'<li>本周没抓到：{esc("；".join(notes["missing"]))}</li>' if notes.get("missing") else ""

    charts = [{"title": gr.SOURCES[s], "note": "7 日均值" if s == "ornn" else "每日读数",
               "series": [{"name": g["gpu"], "points": g["indexed"][s]}
                          for g in summary["gpus"] if g["indexed"][s]]}
              for s in (summary["primary"], summary["check"])]
    payload = json.dumps([c for c in charts if c["series"]], ensure_ascii=False).replace("<", "\\u003c")
    warn = f'<p class="stale">⚠ {esc(stale)}</p>' if stale else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>算力监控 · {notes["analysis_date"]}</title><style>{CSS}</style></head><body><main>
<p class="eyebrow">算力监控速览 · 租一张 AI 显卡，一小时多少钱</p>
<section class="panel"><header><div><h1>算力监控：GPU 租金</h1>
<p class="meta">分析 {notes["analysis_date"]} · 数据截至 {summary["as_of"]}</p></div>
<a class="report" href="{quote(md_name)}">{icon("doc", 16)}查看完整报告</a></header>
{warn}
<div class="verdict {tone}"><div class="verdict-icon">{icon(tone, 28)}</div><div><div class="verdict-title">{label}</div>
<div class="verdict-lead">{bold(notes["headline"])}</div><div class="verdict-sub">{meaning}。</div></div></div>
<div class="tiles">{"".join(tiles)}</div>
<p class="hint">美元 / 每张卡每小时，{main} 指数；{check} 是另一家指数，用来核对方向。型号越往右越新。</p>
<h3>一分钟结论</h3><ol class="takeaways">{points}</ol>
<h3>四周走势，两家指数对着看</h3>
<p class="hint">四周前都当作 100。线往上是变贵，往下是变便宜。</p>
<div class="charts" id="charts"></div>
<h3>当前读数与改判条件</h3><p class="hint">{READING_NOTE}</p><div class="cards">{cards}</div>
<h3>提前预警的信号</h3><ul class="signals">{signals}</ul>
<h3>下周盯三件事</h3><ol class="takeaways three">{numbered([(w, None) for w in notes["watch"]])}</ol>
<details class="more"><summary>数据明细、口径与来源</summary>
<h4>两家指数对照</h4><div class="scroll"><table><thead><tr><th>显卡</th><th>{main}</th><th>四周</th><th>{check}</th><th>四周</th><th>方向</th></tr></thead>
<tbody>{price_rows}</tbody></table></div><ul>{ratio_rows}</ul>{quotes}
<h4>口径</h4><ul>{"".join(f"<li>{esc(line)}</li>" for line in rule_lines())}</ul>
<h4>来源</h4><ul><li><a href="{gr.SD_BASE}" target="_blank" rel="noopener">Silicon Data 指数</a></li>
<li><a href="https://data.ornn.com/preview" target="_blank" rel="noopener">Ornn OCPI</a></li>{sources}{missing}</ul></details></section>
<footer>{DISCLAIMER}</footer></main><div id="tip" role="status"></div>
<script type="application/json" id="data">{payload}</script><script>{JS}</script></body></html>
"""


# Colours, panel, verdict and numbered cards follow the other monitor-* pages.
CSS = """
:root{color-scheme:light;--bg:#f6f6f4;--surface:#ffffff;--surface-alt:#fafaf8;--text:#191919;--muted:#666666;--line:#e3e3e0;
--link:#257de0;--good:#0aac23;--good-ink:#006c10;--warning:#fbb315;--warn-ink:#8a5a00;--critical:#dc3c3d;--crit-ink:#b42324;--neutral:#8a8a8a;
--s0:#257de0;--s1:#f47230;--s2:#00b894;--s3:#f2a600}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#111111;--surface:#191919;--surface-alt:#212121;--text:#efefef;--muted:#9c9c9c;--line:#2e2e2e;
--link:#338ced;--good-ink:#3ccf55;--warn-ink:#fbb315;--crit-ink:#f07071;--s0:#338ced;--s1:#e76624;--s2:#00a888;--s3:#d28e05}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Segoe UI",sans-serif}
main{max-width:1080px;margin:0 auto;padding:24px 20px 48px}
.eyebrow{margin:0;color:var(--muted);font-size:13px}
.panel{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:22px;margin-top:10px}
header{display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
h1{margin:0;font-size:22px;line-height:1.3}.meta{margin:3px 0 0;color:var(--muted);font-size:13px}
.report{display:inline-flex;flex:none;align-items:center;gap:6px;padding:7px 12px;border-radius:8px;border:1px solid var(--line);color:var(--text);text-decoration:none;font-size:14px}
.report:hover{border-color:var(--link);color:var(--link)}.icon{flex:none}
.stale{margin:12px 0 0;color:var(--warn-ink);font-size:14px}
.verdict{display:flex;gap:14px;margin:16px 0;padding:14px 16px;border-radius:12px;border-left:5px solid var(--neutral);background:color-mix(in srgb,var(--neutral) 9%,transparent)}
.verdict.up{border-color:var(--good);background:color-mix(in srgb,var(--good) 9%,transparent)}
.verdict.down{border-color:var(--critical);background:color-mix(in srgb,var(--critical) 9%,transparent)}
.verdict.warn{border-color:var(--warning);background:color-mix(in srgb,var(--warning) 12%,transparent)}
.verdict-icon{color:var(--muted);padding-top:2px}.up .verdict-icon{color:var(--good-ink)}.down .verdict-icon{color:var(--crit-ink)}.warn .verdict-icon{color:var(--warn-ink)}
.verdict-title{font-size:20px;font-weight:650}.verdict-lead{font-weight:600;font-size:16px}.verdict-sub{color:var(--muted);font-size:14px}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.tile{padding:12px 14px;border:1px solid var(--line);border-radius:10px}
.tile-name{font-size:13px;color:var(--muted)}.price{font-size:26px;font-weight:650;line-height:1.3}
dl{display:grid;grid-template-columns:auto 1fr;gap:0 8px;margin:4px 0 0;font-size:13px;font-variant-numeric:tabular-nums}dt{color:var(--muted)}dd{margin:0;white-space:nowrap}
span.up{color:var(--good-ink)}span.down{color:var(--crit-ink)}span.flat,span.na{color:var(--muted)}
.sub{font-size:13px;color:var(--muted);margin-top:4px}.sub b{color:var(--text)}
.hint{margin:8px 0;color:var(--muted);font-size:13px}h3{font-size:16px;margin:22px 0 10px}h4{font-size:14px;margin:16px 0 4px}
.takeaways{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.takeaways.three{grid-template-columns:repeat(3,minmax(0,1fr))}
.takeaways li{display:flex;gap:10px;align-items:flex-start;padding:10px 12px;border:1px solid var(--line);border-radius:9px;background:var(--surface-alt)}
.num{flex:none;width:21px;height:21px;border-radius:50%;background:var(--text);color:var(--surface);font-size:11.5px;display:flex;align-items:center;justify-content:center;margin-top:1px}
.tk-head{font-size:14px;line-height:1.55}
details summary{cursor:pointer;color:var(--muted);font-size:13px}details p{margin:3px 0 0;color:var(--muted);font-size:13px;line-height:1.55}
.charts{display:grid;grid-template-columns:1fr 1fr;gap:12px}.chart{padding:12px 14px;border:1px solid var(--line);border-radius:10px;min-width:0}
.chart-title{font-size:14px;font-weight:600}.chart-title small{font-weight:400;margin-left:6px;color:var(--muted);font-size:13px}
.legend{display:flex;flex-wrap:wrap;gap:2px 12px;font-size:12px;color:var(--muted)}.legend i,#tip i{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:5px;vertical-align:middle}
.chart svg{display:block;width:100%;touch-action:pan-y}.chart text{font-size:11px;fill:var(--muted);font-variant-numeric:tabular-nums}.chart text.end{fill:var(--text)}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:12px}.card{padding:12px 14px;border:1px solid var(--line);border-radius:10px}
.card-head{display:flex;justify-content:space-between;align-items:center;gap:8px;font-size:13px;font-weight:600;color:var(--muted)}
.range{font-size:18px;font-weight:650}.range small{font-weight:400;font-size:13px;margin-left:8px;color:var(--muted)}.card>p{margin:2px 0 6px;font-size:14px}
.pill{flex:none;font-size:12px;font-weight:600;padding:1px 8px;border-radius:999px;background:var(--line);white-space:nowrap}
.pill.up{background:color-mix(in srgb,var(--good) 14%,transparent)}.pill.down{background:color-mix(in srgb,var(--critical) 13%,transparent)}
.signals{list-style:none;margin:0;padding:0;border:1px solid var(--line);border-radius:10px;font-size:14px}
.signals li{display:flex;gap:12px;align-items:baseline;padding:10px 14px;border-top:1px solid var(--line)}.signals li:first-child{border-top:0}
.signals small{display:block;color:var(--muted);font-size:13px}a{color:var(--link)}
.more{margin-top:22px;font-size:14px}.more>summary{font-size:14px}.more ul{padding-left:20px;margin:6px 0}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;margin-top:6px;font-variant-numeric:tabular-nums}th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line);white-space:nowrap}th{color:var(--muted);font-weight:500}
footer{margin-top:14px;color:var(--muted);font-size:13px}
#tip{position:fixed;display:none;pointer-events:none;z-index:9;padding:8px 10px;border-radius:8px;background:var(--surface);border:1px solid var(--line);font-size:13px;box-shadow:0 4px 14px #0002}
@media (max-width:760px){main{padding:16px 12px 32px}.panel{padding:16px}.tiles{grid-template-columns:1fr 1fr;gap:8px}.tile{padding:10px}.charts,.cards,.takeaways,.takeaways.three{grid-template-columns:1fr}}
@media (max-width:480px){header{flex-direction:column}.tile{padding:10px 8px}.tile dl{gap:0 6px;font-size:12px}}
"""

JS = """
(function(){
var charts=JSON.parse(document.getElementById('data').textContent),root=document.getElementById('charts'),tip=document.getElementById('tip');
var NS='http://www.w3.org/2000/svg',H=220,T=12,B=24,L=34,R=84,DAY=864e5;
var vals=[];charts.forEach(function(c){c.series.forEach(function(s){s.points.forEach(function(p){vals.push(p[1])})})});
if(!vals.length){root.textContent='历史读数不足，暂时画不出走势。';return}
var step=5;while((Math.max.apply(0,vals)-Math.min.apply(0,vals))/step>6)step*=2;
var lo=Math.floor((Math.min.apply(0,vals)-1)/step)*step,hi=Math.ceil((Math.max.apply(0,vals)+1)/step)*step;
function el(n,a,p){var e=document.createElementNS(NS,n);for(var k in a)e.setAttribute(k,a[k]);p.appendChild(e);return e}
function div(p,c,t){var e=document.createElement('div');if(c)e.className=c;if(t!=null)e.textContent=t;p.appendChild(e);return e}
function color(name){return 'var(--s'+Math.max(0,['H100','H200','B200','B300'].indexOf(name))+')'}
function t(d){return Date.parse(d+'T00:00:00Z')}
function pc(v){var d=Math.round((v-100)*10)/10;return (d>0?'+':d<0?'\\u2212':'')+Math.abs(d).toFixed(1)+'%'}
function draw(box,c){
 var old=box.querySelector('svg');if(old)old.remove();
 var W=box.clientWidth-parseFloat(getComputedStyle(box).paddingLeft)*2;if(W<120)return;
 var svg=el('svg',{viewBox:'0 0 '+W+' '+H,height:H,role:'img','aria-label':c.title+'：'+c.series.map(function(s){return s.name+' 四周 '+pc(s.points[s.points.length-1][1])}).join('，')},box);
 var days=c.series.flatMap(function(s){return s.points.map(function(p){return t(p[0])})}),x0=Math.min.apply(0,days),x1=Math.max.apply(0,days);
 var X=function(d){return L+(d-x0)/((x1-x0)||1)*(W-L-R)},Y=function(v){return T+(hi-v)/(hi-lo)*(H-T-B)};
 for(var g=lo;g<=hi;g+=step){el('line',{x1:L,x2:W-R,y1:Y(g),y2:Y(g),stroke:g===100?'var(--muted)':'var(--line)'},svg);el('text',{x:L-6,y:Y(g)+4,'text-anchor':'end'},svg).textContent=g}
 [x0,x1].forEach(function(d,i){el('text',{x:X(d),y:H-6,'text-anchor':i?'end':'start'},svg).textContent=new Date(d).toISOString().slice(5,10)});
 var ends=[];
 c.series.forEach(function(s){
  el('path',{d:s.points.map(function(p,i){return (i?'L':'M')+X(t(p[0])).toFixed(1)+' '+Y(p[1]).toFixed(1)}).join(''),fill:'none',stroke:color(s.name),'stroke-width':2,'stroke-linejoin':'round'},svg);
  var q=s.points[s.points.length-1];el('circle',{cx:X(t(q[0])),cy:Y(q[1]),r:4,fill:color(s.name),stroke:'var(--surface)','stroke-width':2},svg);
  ends.push({y:Y(q[1])+4,s:s.name+' '+pc(q[1])})});
 ends.sort(function(a,b){return a.y-b.y});for(var i=1;i<ends.length;i++)ends[i].y=Math.max(ends[i].y,ends[i-1].y+14);
 var over=ends[ends.length-1].y-(H-B);if(over>0)for(i=ends.length-1;i>=0;i--)ends[i].y=Math.min(ends[i].y,H-B-(ends.length-1-i)*14);
 ends.forEach(function(e){el('text',{x:W-R+8,y:e.y,'class':'end'},svg).textContent=e.s});
 var cur=el('line',{y1:T,y2:H-B,stroke:'var(--text)',opacity:0},svg);
 svg.addEventListener('pointermove',function(ev){
  var r=svg.getBoundingClientRect(),d=Math.round((x0+(ev.clientX-r.left-L)/(W-L-R)*(x1-x0))/DAY)*DAY;d=Math.max(x0,Math.min(x1,d));
  cur.setAttribute('x1',X(d));cur.setAttribute('x2',X(d));cur.setAttribute('opacity',.4);
  tip.textContent='';var iso=new Date(d).toISOString().slice(0,10);div(tip,'',iso);
  c.series.forEach(function(s){var p=s.points.find(function(p){return p[0]===iso});if(!p)return;var row=div(tip),k=document.createElement('i');k.style.background=color(s.name);row.appendChild(k);var b=document.createElement('b');b.textContent=pc(p[1]);row.appendChild(b);row.appendChild(document.createTextNode(' '+s.name))});
  tip.style.display='block';var w=tip.offsetWidth;tip.style.left=Math.max(4,Math.min(innerWidth-w-4,ev.clientX+14))+'px';tip.style.top=Math.max(4,ev.clientY-tip.offsetHeight-10)+'px'});
 svg.addEventListener('pointerleave',function(){tip.style.display='none';cur.setAttribute('opacity',0)});
}
charts.forEach(function(c){
 var box=div(root,'chart'),h=div(box,'chart-title',c.title),n=document.createElement('small');n.textContent=c.note;h.appendChild(n);
 var lg=div(box,'legend');c.series.forEach(function(s){var e=document.createElement('span'),k=document.createElement('i');k.style.background=color(s.name);e.appendChild(k);e.appendChild(document.createTextNode(s.name));lg.appendChild(e)});
 draw(box,c);var w=box.clientWidth;new ResizeObserver(function(){if(box.clientWidth!==w){w=box.clientWidth;draw(box,c)}}).observe(box)});
})();
"""


# ----------------------------------------------------------------------- CLI

def unique_stem(out_dir: Path, stem: str) -> str:
    """First stem free for all three files, so a revision always stays a matched set."""
    n, candidate = 0, stem
    while any((out_dir / f"{candidate}{ext}").exists() for ext in (".md", ".html", ".json")):
        n += 1
        candidate = f"{stem}({n})"
    return candidate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--notes", type=Path, required=True, help="agent-written notes JSON")
    parser.add_argument("--cache", type=Path, default=gr.DEFAULT_CACHE)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    try:
        notes = json.loads(args.notes.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"无法读取 {args.notes}：{exc}", file=sys.stderr)
        return 1
    errors = validate_notes(notes) if isinstance(notes, dict) else ["notes 必须是 JSON 对象"]
    if errors:
        print("notes 需要修改：\n" + "\n".join(f"- {e}" for e in errors), file=sys.stderr)
        return 1
    analysis_date = date.fromisoformat(notes["analysis_date"])
    summary = gr.summarize(gr.load_cache(args.cache), analysis_date)
    if not summary["gpus"]:
        print(f"{args.cache} 里没有 {analysis_date} 之前的读数，请先运行 gpu_rental.py fetch", file=sys.stderr)
        return 1

    age = (analysis_date - date.fromisoformat(summary["oldest"])).days
    stale = f"部分读数停在 {summary['oldest']}，距今 {age} 天，结论可能已过时。" if age > STALE_DAYS else None
    before, trends = previous_views(
        args.out_dir, notes["analysis_date"],
        extract=lambda snap: {target: row["trend"] for target, row in reading_rows(snap["summary"]).items()})
    computed = reading_rows(summary)
    if absent := [row["target"] for row in notes["readings"] if row["target"] not in computed]:
        print(f"缓存里没有这些标的的读数，请从 readings 删掉：{'、'.join(absent)}", file=sys.stderr)
        return 1
    readings = []
    for row in notes["readings"]:
        target, values = row["target"], computed[row["target"]]
        readings.append({"target": target, **values, "label": TRENDS[values["trend"]], "fact": row["fact"],
                         "change": trend_history(values["trend"], trends, target),
                         "rule": change_rule(target, values["trend"])})

    stem = unique_stem(args.out_dir, f"{PREFIX}-{notes['analysis_date']}")
    paths = {ext: args.out_dir / f"{stem}.{ext}" for ext in ("md", "html", "json")}
    texts = {
        "md": render_markdown(summary, notes, readings, stale, paths["html"].name),
        "html": render_html(summary, notes, readings, stale, paths["md"].name),
        "json": json.dumps(
            {"schema_version": 1, "analysis_date": notes["analysis_date"], "data_date": summary["as_of"],
             "state": summary["state"]["code"], "state_label": state_text(summary)[0],
             "compared_with": before, "summary": summary, "readings": readings, "notes": notes},
            ensure_ascii=False, indent=2) + "\n",
    }
    try:
        for ext, content in texts.items():
            require_clean(content, paths[ext].name)
    except WordingError as exc:
        print(f"{exc}\n请改 notes 后重跑", file=sys.stderr)
        return 1
    args.out_dir.mkdir(parents=True, exist_ok=True)
    for ext, content in texts.items():
        paths[ext].write_text(content, encoding="utf-8")
    for path in paths.values():
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

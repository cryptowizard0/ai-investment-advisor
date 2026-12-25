#!/usr/bin/env python3
"""Build the gold risk report: Markdown, one plain-language HTML page, JSON snapshot.

Readings and scores come from the history kept by gold.py. The agent supplies only
judgement through a notes JSON (see assets/notes-template.json). Stop-loss, position
and options advice goes into the Markdown file only: it is refused elsewhere in the
notes and left out of both the page and the snapshot the website is built from.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gold  # noqa: E402  (also puts the monitor-ai-capex scripts on the path)
import ai_capex as ac  # noqa: E402
import render_ai_capex as rc  # noqa: E402  (also puts the monitor-gpu-rental scripts on the path)
import render_gpu_rental as base  # noqa: E402
from render_gpu_rental import bold, cell, esc, icon, numbered  # noqa: E402

DEFAULT_OUT = Path("output/monitor")
PREFIX = "monitor-gold"
STATES = {  # label, meaning, page tone
    "calm": ("低风险", "压力不大，没有明显过热", "up"),
    "watch": ("中等风险", "有的指标在施压，有的还平静", "flat"),
    "alert": ("高风险", "多数指标承压或过热", "warn"),
    "danger": ("极高风险", "几乎所有指标都到了极端", "down"),
}
ANCHORS = ("地缘风险", "利率环境", "央行购金")
STRENGTHS = {"强": "up", "中": "flat", "弱": "down"}
STANCES = ("加仓", "持有", "观望", "减仓", "离场", "做空")
STRATEGY = {"stop_loss": "止损位", "position": "仓位", "options": "期权", "invalid_if": "什么情况推翻"}
MAX_STRATEGY = 100
ADVICE = re.compile(r"止损|止盈|仓位|期权|建议(?:买|卖|加|减|清|持|做)")
DISCLAIMER = "风险分是按固定规则算出的读数，标尺和分界是经验值，不预测涨跌。本页仅供研究参考，不构成投资建议。"


# --------------------------------------------------------------------- notes

def texts(node: Any, where: str = "") -> list[tuple[str, str]]:
    """Every string in the notes with its path, so advice cannot hide in any field."""
    if isinstance(node, dict):
        return [t for k, v in node.items() for t in texts(v, f"{where} {k}".strip())]
    if isinstance(node, list):
        return [t for i, v in enumerate(node, 1) for t in texts(v, f"{where} 第 {i} 条")]
    return [(where, node)] if isinstance(node, str) else []


def validate_notes(notes: dict[str, Any], indicators: list[dict[str, Any]]) -> list[str]:
    errors = rc.validate_notes(notes, indicators)  # headline, points, comments, verdicts, watch, sources
    check = base.NotesChecker(notes)
    anchors = check.rows("anchors", len(ANCHORS), len(ANCHORS))
    if anchors and [a.get("target") for a in anchors] != list(ANCHORS):
        check.errors.append(f"anchors：target 依次写 {'、'.join(ANCHORS)}")
    for i, row in enumerate(anchors, 1):
        where = f"anchors 第 {i} 条"
        check.text(row.get("reason"), f"{where} reason")
        if row.get("strength") not in STRENGTHS:
            check.errors.append(f"{where} strength：只能是 {'、'.join(STRENGTHS)}")
        check.day(row.get("date"), where)
        check.url(row, where)
    strategy = notes.get("strategy")
    if not isinstance(strategy, dict):
        check.errors.append("strategy：必须是对象")
    else:
        if strategy.get("stance") not in STANCES:
            check.errors.append(f"strategy stance：只能是 {'、'.join(STANCES)}")
        for key in STRATEGY:
            check.text(strategy.get(key), f"strategy {key}", MAX_STRATEGY)
    public = {k: v for k, v in notes.items() if k != "strategy"}
    check.errors += [f"{where}：不能写「{found[0]}」，操作建议只放 strategy"
                     for where, text in texts(public) if (found := ADVICE.search(text))]
    return errors + check.errors


# ---------------------------------------------------------------- formatting

def marks(row: dict[str, Any]) -> list[str]:
    """A failed source and a source that simply has nothing newer must not look the same."""
    carried = "取数失败，沿用上次" if row["failed"] else "没有新数据，与上次相同" if row["carried"] else None
    return [text for text in (carried, "偏旧" if row["stale"] else None) if text]


def failed_text(summary: dict[str, Any]) -> str | None:
    names = [r["name"] for r in summary["indicators"] if r["failed"]]
    return f"这些读数本次取数失败，沿用上次：{'、'.join(names)}" if names else None


def warnings(summary: dict[str, Any]) -> list[str]:
    return [t for t in (rc.crossing(summary, STATES), failed_text(summary), rc.stale_text(summary)) if t]


def price_text(summary: dict[str, Any]) -> str:
    price = summary["price"]
    change = "" if price["change_pct"] is None else f"，较上次 {base.signed(price['change_pct'])}"
    return f"金价 {price['value_text']}（{price['asof']} 收盘{change}{'，取数失败，沿用上次' if price['failed'] else ''}）"


def rule_lines() -> list[str]:
    return [
        "每个指标按自己的标尺换算成 0–100 分：到「安全线」为 0，到「风险线」为 100，中间按比例，超出按两端算。",
        "风险分是七个分数按权重的平均；30、60、80 是四个区间的分界，正好等于分界时算进更高的区间。",
        "分位 = 过去这段时间里，比当前低的读数占多少。持仓固定用占总持仓的比例，不用手数。",
        "期货溢价已经扣掉同期国债利率，因为正常的期货溢价本来就包含资金成本。",
        "历史风险分一律用当前标尺重算，所以改标尺后，和以前页面上印的数字可能不同。",
        "支撑金价的三个因素靠查资料判断，不计分。权重、标尺和分界是经验值。",
    ]


# ------------------------------------------------------------------ markdown

def render_markdown(summary: dict[str, Any], notes: dict[str, Any], html_name: str) -> str:
    label, meaning, _ = STATES[summary["zone"]]
    by_id = {r["id"]: r for r in summary["indicators"]}
    comments = notes["comments"]
    edge = rc.edge_text(summary, gold.ZONES)
    numbers = iter("一二三四五六七八")

    def heading(title: str) -> list[str]:
        return ["", f"## {next(numbers)}、{title}", ""]

    out = [f"# 黄金风险监控（{notes['analysis_date']}）", "", "作者：InvestmentFlow", "",
           f"> 最新读数 {summary['as_of']} ｜ 最旧读数 {summary['oldest']} ｜ [网页版]({quote(html_name)})", ""]
    if summary["trigger"]:
        out += [f"**本次为事件触发的提前更新：{summary['trigger']}**", ""]
    out += [line for text in warnings(summary) for line in (f"> ⚠️ {text}", "")]
    out += [f"**风险分 {summary['composite']:g} / 100，{label}**：{meaning}。{rc.compare_text(summary)}。{f'{edge}。' if edge else ''}", "",
            f"{price_text(summary)}。", "", f"**{notes['headline'].replace('**', '')}**"]
    out += heading("要点")
    for i, p in enumerate(notes["points"], 1):
        out.append(f"{i}. {p['text']}")
        if p.get("detail"):
            out.append(f"   - {p['detail']}")
    out += [*heading("五个维度"), "| 维度 | 风险分 | 较上次 | 占权重 | 风险方向 | 较上期 | 理由 | 升温条件 | 降温条件 |",
            "|---|---:|---:|---:|---|---|---|---|---|"]
    out += [f"| {p['name']} | {p['score']:g} | {rc.points_text(p['change'])} | {p['share']:g}% | {v['view']} | "
            f"{v['change']} | {cell(v['reason'])} | {cell(v['up_if'])} | {cell(v['down_if'])} |"
            for p, v in zip(summary["pillars"], notes["verdicts"])]
    if summary["previous"] is not None:
        out += heading("变化最大的两个指标")
        out += [f"- **{r['name']}**：{r['previous_text']} → {r['value_text']}，拉动风险分 {rc.points_text(r['impact'])}。"
                f"{comments[r['id']]}" for r in (by_id[i] for i in summary["movers"])] or ["- 没有指标的分数发生变化。"]
    out += [*heading("七个指标"), "| 指标 | 维度 | 最新 | 风险分 | 较上次 | 权重 | 怎么读 | 数据日期 | 出处 |",
            "|---|---|---:|---:|---:|---:|---|---|---|"]
    for r in summary["indicators"]:
        mark = f"（{'、'.join(marks(r))}）" if marks(r) else ""
        out.append(f"| {cell(r['name'])} | {r['pillar']} | {r['value_text']} | {r['score']} | {rc.points_text(r['score_change'])} | "
                   f"{r['share']:g}% | {cell(comments[r['id']])} | {r['asof']}{mark} | [{cell(r['source'])}]({r['url']}) |")
    out += [*heading("什么在支撑金价（不计分）"), "| 因素 | 支撑力度 | 判断 | 来源 |", "|---|---|---|---|"]
    out += [f"| {a['target']} | {a['strength']} | {cell(a['reason'])} | [{a['date']}]({a['url']}) |" for a in notes["anchors"]]
    strategy = notes["strategy"]
    out += [*heading("操作建议（只在本文件，不进网页）"), "| 项目 | 内容 |", "|---|---|", f"| 方向 | **{strategy['stance']}** |"]
    out += [f"| {name} | {cell(strategy[key])} |" for key, name in STRATEGY.items()]
    out += [*heading("接下来盯三件事"), *[f"{i}. {w}" for i, w in enumerate(notes["watch"], 1)]]
    if len(summary["history"]) > 1:
        out += ["", "## 历次风险分", "", "| 日期 | 风险分 | 区间 |", "|---|---:|---|"]
        out += [f"| {day} | {score:g} | {STATES[ac.zone(score, gold.ZONES)][0]} |" for day, score in reversed(summary["history"])]
    out += ["", "## 口径与来源", "", *[f"- {line}" for line in rule_lines()], "",
            "| 指标 | 安全线（0 分） | 风险线（100 分） | 说明 |", "|---|---:|---:|---|"]
    out += [f"| {cell(r['name'])} | {rc.ruler(r, 'risk_low')} | {rc.ruler(r, 'risk_high')} | {cell(r['desc'])} |"
            for r in summary["indicators"]]
    out += ["", *[f"- [{cell(s['title'])}]({s['url']})" for s in notes.get("sources", [])]]
    if notes.get("missing"):
        out.append(f"- 没查到或没核实：{'；'.join(notes['missing'])}")
    return "\n".join([*out, "", f"*{DISCLAIMER}*", ""])


# ---------------------------------------------------------------------- html

def render_html(summary: dict[str, Any], notes: dict[str, Any], md_name: str) -> str:
    label, meaning, tone = STATES[summary["zone"]]
    edge = rc.edge_text(summary, gold.ZONES)
    event = f'<p class="hint">本次为提前更新：{esc(summary["trigger"])}</p>' if summary["trigger"] else ""
    alerts = "".join(f'<p class="stale">{esc(text)}</p>' for text in warnings(summary))
    tiles = "".join(
        f'<div class="tile"><div class="tile-name">{esc(p["name"])} · 占 {p["share"]:g}%</div>'
        f'<div class="price">{p["score"]:g}<small>{rc.change_span(p["change"])}</small></div>'
        f'<div class="bar"><b class="{rc.score_tone(p["score"], gold.ZONES)}" style="width:{p["score"]:g}%"></b></div></div>'
        for p in summary["pillars"])
    items = "".join(rc.indicator_item(r, notes["comments"][r["id"]], marks(r), gold.ZONES) for r in summary["indicators"])
    anchors = "".join(
        f'<div class="card"><div class="card-head"><span>{esc(a["target"])}</span>'
        f'<span class="pill {STRENGTHS[a["strength"]]}">支撑{a["strength"]}</span></div><p>{bold(a["reason"])}</p>'
        f'<p class="hint"><a href="{esc(a["url"])}" target="_blank" rel="noopener">来源 {a["date"]}</a></p></div>'
        for a in notes["anchors"])
    rulers = "".join(f'<tr><td>{esc(r["name"])}</td><td>{r["share"]:g}%</td><td>{rc.ruler(r, "risk_low")}</td>'
                     f'<td>{rc.ruler(r, "risk_high")}</td></tr>' for r in summary["indicators"])
    sources = "".join(f'<li><a href="{esc(s["url"])}" target="_blank" rel="noopener">{esc(s["title"])}</a></li>'
                      for s in notes.get("sources", []))
    missing = f'<li>没查到或没核实：{esc("；".join(notes["missing"]))}</li>' if notes.get("missing") else ""
    extra = f"<h4>其他来源</h4><ul>{sources}{missing}</ul>" if sources or missing else ""

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>黄金风险 · {notes["analysis_date"]}</title><style>{base.CSS}{rc.CSS}{CSS}</style></head><body><main>
<p class="eyebrow">黄金监控速览 · 现在的金价，承受着多大压力</p>
<section class="panel"><header><div><h1>黄金风险</h1>
<p class="meta">分析 {notes["analysis_date"]} · 数据截至 {summary["as_of"]}</p><p class="meta">{esc(price_text(summary))}</p></div>
<a class="report" href="{quote(md_name)}">{icon("doc", 16)}查看完整报告</a></header>
{event}{alerts}
<div class="verdict {tone}"><div class="verdict-icon">{icon(tone, 28)}</div><div><div class="verdict-title">{label}</div>
<div class="verdict-lead">{bold(notes["headline"])}</div><div class="verdict-sub">{meaning}。</div></div></div>
<div class="score"><div class="score-num">{summary["composite"]:g}<small>/ 100</small></div>
<div class="score-side">{rc.gauge(summary, STATES, gold.ZONES, "风险分")}<p class="hint">风险分，越高越危险。{rc.compare_text(summary)}。{f"<b>{edge}。</b>" if edge else ""}</p></div></div>
<div class="tiles five">{tiles}</div>
<h3>一分钟结论</h3><ol class="takeaways">{numbered([(p["text"], p.get("detail")) for p in notes["points"]])}</ol>
{rc.mover_cards(summary, notes["comments"], "风险分")}{rc.trend(summary["history"], gold.ZONES, "风险分")}
<h3>七个指标</h3><ul class="inds">{items}</ul>
<h3>接下来怎么看</h3><div class="cards three">{rc.verdict_cards(notes["verdicts"])}</div>
<h3>什么在支撑金价</h3><div class="cards three">{anchors}</div>
<h3>接下来盯三件事</h3><ol class="takeaways three">{numbered([(w, None) for w in notes["watch"]])}</ol>
<details class="more"><summary>怎么算的、标尺与来源</summary>
<h4>口径</h4><ul>{"".join(f"<li>{esc(line)}</li>" for line in rule_lines())}</ul>
<h4>每个指标的标尺</h4><div class="scroll"><table><thead><tr><th>指标</th><th>权重</th><th>安全线（0 分）</th><th>风险线（100 分）</th></tr></thead>
<tbody>{rulers}</tbody></table></div>{extra}</details></section>
<footer>{DISCLAIMER}</footer></main></body></html>
"""


# Added to the two shared stylesheets; only the row of five tiles is new.
CSS = """
.tiles.five{grid-template-columns:repeat(5,minmax(0,1fr))}
@media (max-width:760px){.tiles.five{grid-template-columns:repeat(2,minmax(0,1fr))}.tiles.five .tile:first-child{grid-column:1/-1}}
"""


# ----------------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--notes", type=Path, required=True, help="agent-written notes JSON")
    parser.add_argument("--cache", type=Path, default=gold.DEFAULT_CACHE)
    parser.add_argument("--indicators", type=Path, default=gold.INDICATORS)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    try:
        notes = json.loads(args.notes.read_text(encoding="utf-8"))
        indicators, readings = gold.load_indicators(args.indicators), ac.load_readings(args.cache)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return gold.fail(f"无法读取输入：{exc}")
    errors = validate_notes(notes, indicators) if isinstance(notes, dict) else ["notes 必须是 JSON 对象"]
    if errors:
        return gold.fail("notes 需要修改：\n" + "\n".join(f"- {e}" for e in errors))
    day = notes["analysis_date"]
    summary = gold.summarize(readings, indicators, day)
    if summary is None:
        return gold.fail(f"{args.cache} 里没有 {day} 的完整读数，请先运行 gold.py record")

    before, views = base.previous_views(args.out_dir, day, PREFIX)
    for v in notes["verdicts"]:
        v["change"] = base.view_change(v["view"], views.get(v["target"]), rc.VIEWS)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = base.unique_stem(args.out_dir, f"{PREFIX}-{day}")
    paths = {ext: args.out_dir / f"{stem}.{ext}" for ext in ("md", "html", "json")}
    paths["md"].write_text(render_markdown(summary, notes, paths["html"].name), encoding="utf-8")
    paths["html"].write_text(render_html(summary, notes, paths["md"].name), encoding="utf-8")
    ac.save_json(paths["json"], {
        "schema_version": 1, "analysis_date": day, "data_date": summary["as_of"], "state": summary["zone"],
        "state_label": STATES[summary["zone"]][0], "compared_with": before, "summary": summary,
        "notes": {k: v for k, v in notes.items() if k != "strategy"}})
    for path in paths.values():
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Build the AI capex risk report: Markdown, one plain-language HTML page, JSON snapshot.

Scores, changes and zones come from the readings history. The agent supplies only
judgement through a notes JSON (see assets/notes-template.json). Page style, note
checks and file naming are shared with the GPU rental report.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ai_capex as ac  # noqa: E402  (also puts the monitor-gpu-rental scripts on the path)
import render_gpu_rental as base  # noqa: E402
from render_gpu_rental import bold, cell, esc, icon, numbered  # noqa: E402

DEFAULT_OUT = Path("output/monitor")
PREFIX = "monitor-ai-capex"
EDGE = 2  # points from a zone line that count as "on the line"
STATES = {  # label, meaning, page tone
    "calm": ("平稳", "总体压力不大", "up"),
    "watch": ("留意", "开始有压力，整体还撑得住", "flat"),
    "alert": ("警戒", "压力已经不小，开支有放慢的可能", "warn"),
    "danger": ("高危", "压力很大，开支很可能要砍", "down"),
}
States = dict[str, tuple[str, str, str]]
Renderer = Callable[[dict[str, Any], dict[str, Any], str], str]
VIEWS = {"降温": -1, "持平": 0, "升温": 1}
VIEW_TONE = {"降温": ("up", "▼"), "持平": ("flat", "→"), "升温": ("down", "▲")}
DISCLAIMER = "综合系数是按固定规则算出的风险读数，界线是经验值，没有经过历史回测。本页仅供研究参考，不构成投资建议。"


# --------------------------------------------------------------------- notes

def validate_notes(notes: dict[str, Any], indicators: list[dict[str, Any]]) -> list[str]:
    check = base.NotesChecker(notes)
    check.day(notes.get("analysis_date"), "analysis_date")
    check.text(notes.get("headline"), "headline")
    check.points()
    comments = notes.get("comments")
    comments = comments if isinstance(comments, dict) else {}
    ids = [r["id"] for r in indicators]
    for name in ids:
        check.text(comments.get(name), f"comments {name}")
    check.errors.extend(f"comments {name}：不在 indicators.json 里" for name in comments if name not in ids)
    pillars = ac.pillars_of(indicators)
    verdicts = check.rows("verdicts", len(pillars), len(pillars))
    if verdicts and [v.get("target") for v in verdicts] != pillars:
        check.errors.append(f"verdicts：target 依次写 {'、'.join(pillars)}")
    for i, row in enumerate(verdicts, 1):
        for key in ("reason", "up_if", "down_if"):
            check.text(row.get(key), f"verdicts 第 {i} 条 {key}")
        if row.get("view") not in VIEWS:
            check.errors.append(f"verdicts 第 {i} 条 view：只能是 {'、'.join(VIEWS)}")
    check.watch()
    check.sources_and_missing()
    return check.errors


# ---------------------------------------------------------------- formatting

def points_text(value: float | None) -> str:
    if value is None:
        return "—"
    return "持平" if value == 0 else f"{value:+g}".replace("-", "−")


def crossing(summary: dict[str, Any], states: States) -> str | None:
    if summary["previous_zone"] in (None, summary["zone"]):
        return None
    return f"【区间变化】{states[summary['previous_zone']][0]} → {states[summary['zone']][0]}"


def edge_text(summary: dict[str, Any], zones: ac.Zones) -> str:
    """Say so when the score sits next to a zone line: one reading could flip the label."""
    line = min((floor for floor, _ in zones if floor), key=lambda v: abs(summary["composite"] - v))
    return f"离 {line} 的分界不到 {EDGE} 分，一个读数变化就可能换区间" if abs(summary["composite"] - line) < EDGE else ""


def compare_text(summary: dict[str, Any]) -> str:
    if summary["previous"] is None:
        return "首次记录，还没有上一次可比"
    return f"较 {summary['previous_run']} 的 {summary['previous']:g}：{points_text(summary['change'])}"


def stale_text(summary: dict[str, Any]) -> str | None:
    names = [r["name"] for r in summary["indicators"] if r["stale"]]
    return f"这些读数已经偏旧：{'、'.join(names)}（占权重 {summary['stale_weight']}%）" if names else None


def tags(row: dict[str, Any]) -> list[str]:
    return [text for flag, text in ((row["carried"], "沿用上次"), (row["stale"], "偏旧")) if flag]


def rule_lines() -> list[str]:
    return [
        "每个指标按自己的标尺换算成 0–100 分：到「安全线」为 0，到「风险线」为 100，中间按比例，超出按两端算。",
        "综合系数是八个分数按权重的平均；30、50、70 是四个区间的分界。",
        "历史系数一律用当前标尺重算，所以改标尺后，和以前页面上印的数字可能不同。",
        "GPU 两项来自租金监控：涨跌取主指数，上涨占比同时看两家指数，两家方向相反时会停在中间。",
        "权重、标尺和分界都是经验值，没有经过历史回测。",
    ]


# ------------------------------------------------------------------ markdown

def render_markdown(summary: dict[str, Any], notes: dict[str, Any], html_name: str) -> str:
    label, meaning, _ = STATES[summary["zone"]]
    by_id = {r["id"]: r for r in summary["indicators"]}
    edge = edge_text(summary, ac.ZONES)
    edge = f"{edge}。" if edge else ""
    numbers = iter("一二三四五六")

    def heading(title: str) -> list[str]:
        return ["", f"## {next(numbers)}、{title}", ""]

    out = [f"# AI 资本开支风险监控（{notes['analysis_date']}）", "",
           f"> 最新读数 {summary['as_of']} ｜ 最旧读数 {summary['oldest']} ｜ [网页版]({quote(html_name)})", ""]
    if crossed := crossing(summary, STATES):
        out += [f"**{crossed}**", ""]
    out += [f"**综合系数 {summary['composite']:g} / 100，{label}**：{meaning}。{compare_text(summary)}。{edge}", "",
            f"**{notes['headline'].replace('**', '')}**", ""]
    if stale := stale_text(summary):
        out += [f"> ⚠️ {stale}", ""]
    out += heading("要点")[1:]
    for i, p in enumerate(notes["points"], 1):
        out.append(f"{i}. {p['text']}")
        if p.get("detail"):
            out.append(f"   - {p['detail']}")
    out += [*heading("三个支柱"), "| 支柱 | 风险分 | 较上次 | 占权重 | 风险方向 | 较上期 | 理由 | 升温条件 | 降温条件 |",
            "|---|---:|---:|---:|---|---|---|---|---|"]
    for p, v in zip(summary["pillars"], notes["verdicts"]):
        out.append(f"| {p['name']} | {p['score']:g} | {points_text(p['change'])} | {p['share']:g}% | {v['view']} | "
                   f"{v['change']} | {cell(v['reason'])} | {cell(v['up_if'])} | {cell(v['down_if'])} |")
    if summary["previous"] is not None:
        out += heading("变化最大的两个指标")
        out += [f"- **{r['name']}**：{r['previous_text']} → {r['value_text']}，拉动综合系数 {points_text(r['impact'])}。"
                f"{notes['comments'][r['id']]}" for r in (by_id[i] for i in summary["movers"])] or ["- 没有指标的分数发生变化。"]
    out += [*heading("八个指标"),
            "| 指标 | 支柱 | 最新 | 风险分 | 较上次 | 权重 | 怎么读 | 数据日期 | 出处 |",
            "|---|---|---:|---:|---:|---:|---|---|---|"]
    for r in summary["indicators"]:
        mark = f"（{'、'.join(tags(r))}）" if tags(r) else ""
        out.append(f"| {cell(r['name'])} | {r['pillar']} | {r['value_text']} | {r['score']} | {points_text(r['score_change'])} | "
                   f"{r['share']:g}% | {cell(notes['comments'][r['id']])} | {r['asof']}{mark} | [{cell(r['source'])}]({r['url']}) |")
    out += [*heading("接下来盯三件事"), *[f"{i}. {w}" for i, w in enumerate(notes["watch"], 1)]]
    if len(summary["history"]) > 1:
        out += [*heading("历次综合系数"), "| 日期 | 综合系数 | 区间 |", "|---|---:|---|"]
        out += [f"| {day} | {score:g} | {STATES[ac.zone(score)][0]} |" for day, score in reversed(summary["history"])]
    out += ["", "## 口径与来源", "", *[f"- {line}" for line in rule_lines()], "",
            "| 指标 | 安全线（0 分） | 风险线（100 分） | 说明 |", "|---|---:|---:|---|"]
    out += [f"| {cell(r['name'])} | {ruler(r, 'risk_low')} | {ruler(r, 'risk_high')} | {cell(r['desc'])} |"
            for r in summary["indicators"]]
    out += ["", *[f"- [{cell(s['title'])}]({s['url']})" for s in notes.get("sources", [])]]
    if notes.get("missing"):
        out.append(f"- 没查到或没核实：{'；'.join(notes['missing'])}")
    out += ["", f"*{DISCLAIMER}*", ""]
    return "\n".join(out)


def ruler(row: dict[str, Any], key: str) -> str:
    return f"{row[key]:g}{row['unit']}".replace("-", "−")


# ---------------------------------------------------------------------- html

def score_tone(score: float, zones: ac.Zones) -> str:
    return f"z-{ac.zone(score, zones)}"


def change_span(value: float | None) -> str:
    """Risk points: up is bad, so a rise is red."""
    if value is None:
        return ""
    tone = "down" if value > 0 else "up" if value < 0 else "flat"
    arrow = "▲" if value > 0 else "▼" if value < 0 else "→"
    return f'<span class="{tone}">{arrow} {points_text(value)}</span>'


def gauge(summary: dict[str, Any], states: States, zones: ac.Zones, name: str) -> str:
    score = summary["composite"]
    tops = [100, *(floor for floor, _ in zones)]
    widths = [(code, top - floor) for (floor, code), top in zip(zones, tops)][::-1]
    previous = (f'<i class="was" style="left:{summary["previous"]:g}%" title="上次 {summary["previous"]:g}"></i>'
                if summary["previous"] is not None else "")
    names = "".join(f'<span style="width:{width}%">{states[code][0]}</span>' for code, width in widths)
    track = "".join(f'<b class="z-{code}" style="flex:{width}"></b>' for code, width in widths)
    return (f'<div class="gauge" role="img" aria-label="{name} {score:g}，满分 100"><div class="track">{track}'
            f'{previous}<i class="now" style="left:{score:g}%"></i></div><div class="names">{names}</div></div>')


def trend(history: list[list[Any]], zones: ac.Zones, name: str) -> str:
    if len(history) < 2:
        return ""
    first, last = (date.fromisoformat(history[i][0]) for i in (0, -1))
    span = (last - first).days
    points = [((date.fromisoformat(day) - first).days / span * 100, score, day) for day, score in history]
    line = " ".join(f"{x:.2f},{100 - y:g}" for x, y, _ in points)
    dots = "".join(f'<i style="left:{x:.2f}%;bottom:{y:g}%" title="{day}：{y:g}"></i>' for x, y, day in points)
    marks = "".join(f'<span style="bottom:{v}%">{v}</span>' for v, _ in reversed(zones) if v)
    return (f'<h3>历次{name}</h3><div class="trend"><div class="plot">{marks}'
            f'<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"><polyline points="{line}"/></svg>{dots}</div>'
            f'<div class="ends"><span>{history[0][0]}</span><span>{history[-1][0]}</span></div></div>')


def mover_cards(summary: dict[str, Any], comments: dict[str, str], name: str) -> str:
    if summary["previous"] is None:
        return ""
    by_id = {r["id"]: r for r in summary["indicators"]}
    cards = "".join(
        f'<div class="card"><div class="card-head"><span>{esc(r["name"])}</span>'
        f'<span>拉动{name} {change_span(r["impact"])}</span></div>'
        f'<div class="range">{esc(r["previous_text"])} → {esc(r["value_text"])}</div><p>{bold(comments[r["id"]])}</p></div>'
        for r in (by_id[i] for i in summary["movers"]))
    return (f'<h3>变化最大的两个指标</h3><div class="cards">{cards}</div>' if cards
            else '<p class="hint">和上次相比，没有指标的分数发生变化。</p>')


def pillar_tiles(summary: dict[str, Any], zones: ac.Zones) -> str:
    return "".join(
        f'<div class="tile"><div class="tile-name">{esc(p["name"])} · 占 {p["share"]:g}%</div>'
        f'<div class="price">{p["score"]:g}<small>{change_span(p["change"])}</small></div>'
        f'<div class="bar"><b class="{score_tone(p["score"], zones)}" style="width:{p["score"]:g}%"></b></div></div>'
        for p in summary["pillars"])


def method_details(summary: dict[str, Any], notes: dict[str, Any], rules: list[str]) -> str:
    """The folded section at the end of the page: rules, rulers, other sources."""
    rulers = "".join(f'<tr><td>{esc(r["name"])}</td><td>{r["share"]:g}%</td><td>{ruler(r, "risk_low")}</td>'
                     f'<td>{ruler(r, "risk_high")}</td></tr>' for r in summary["indicators"])
    sources = "".join(f'<li><a href="{esc(s["url"])}" target="_blank" rel="noopener">{esc(s["title"])}</a></li>'
                      for s in notes.get("sources", []))
    missing = f'<li>没查到或没核实：{esc("；".join(notes["missing"]))}</li>' if notes.get("missing") else ""
    extra = f"<h4>其他来源</h4><ul>{sources}{missing}</ul>" if sources or missing else ""
    return f"""<details class="more"><summary>怎么算的、标尺与来源</summary>
<h4>口径</h4><ul>{"".join(f"<li>{esc(line)}</li>" for line in rules)}</ul>
<h4>每个指标的标尺</h4><div class="scroll"><table><thead><tr><th>指标</th><th>权重</th><th>安全线（0 分）</th><th>风险线（100 分）</th></tr></thead>
<tbody>{rulers}</tbody></table></div>{extra}</details>"""


def indicator_item(row: dict[str, Any], comment: str, marks: list[str], zones: ac.Zones) -> str:
    also = "".join(f' · <a href="{esc(s["url"])}" target="_blank" rel="noopener">{esc(s["title"])}</a>' for s in row.get("also", []))
    return (f'<li><div class="ind-top"><span class="ind-name">{esc(row["name"])}</span>'
            f'<b class="ind-value">{esc(row["value_text"])}</b></div>'
            f'<div class="ind-bar"><div class="bar"><b class="{score_tone(row["score"], zones)}" style="width:{row["score"]}%"></b></div>'
            f'<span>风险 {row["score"]} {change_span(row["score_change"])}</span></div>'
            f'<p>{bold(comment)}</p><small>{esc(row["desc"])}<br>'
            f'<a href="{esc(row["url"])}" target="_blank" rel="noopener">{esc(row["source"])}</a>{also} · {row["asof"]}'
            f'{"".join(f" · {t}" for t in marks)}</small></li>')


def verdict_cards(verdicts: list[dict[str, Any]]) -> str:
    return "".join(
        f'<div class="card"><div class="card-head"><span>{esc(v["target"])}</span>'
        f'<span class="pill {VIEW_TONE[v["view"]][0]}">{VIEW_TONE[v["view"]][1]} 风险{v["view"]}</span></div>'
        f'<p>{bold(v["reason"])}</p><p class="hint">{base.CHANGE_TEXT[v["change"]]}</p>'
        f'<details><summary>什么情况会改判</summary><p><b>风险升温：</b>{bold(v["up_if"])}<br>'
        f'<b>风险降温：</b>{bold(v["down_if"])}</p></details></div>' for v in verdicts)


def render_html(summary: dict[str, Any], notes: dict[str, Any], md_name: str) -> str:
    label, meaning, tone = STATES[summary["zone"]]
    comments = notes["comments"]
    edge = edge_text(summary, ac.ZONES)
    edge = f"<b>{edge}。</b>" if edge else ""
    warnings = "".join(f'<p class="stale">{esc(text)}</p>' for text in (crossing(summary, STATES), stale_text(summary)) if text)

    groups = []
    for p in summary["pillars"]:
        items = "".join(indicator_item(r, comments[r["id"]], tags(r), ac.ZONES)
                        for r in summary["indicators"] if r["pillar"] == p["name"])
        groups.append(f'<h4>{esc(p["name"])}</h4><ul class="inds">{items}</ul>')

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI 资本开支风险 · {notes["analysis_date"]}</title><style>{base.CSS}{CSS}</style></head><body><main>
<p class="eyebrow">资本开支监控速览 · 大厂砸钱建算力，这股劲还能撑多久</p>
<section class="panel"><header><div><h1>AI 资本开支风险</h1>
<p class="meta">分析 {notes["analysis_date"]} · 数据截至 {summary["as_of"]}</p></div>
<a class="report" href="{quote(md_name)}">{icon("doc", 16)}查看完整报告</a></header>
{warnings}
<div class="verdict {tone}"><div class="verdict-icon">{icon(tone, 28)}</div><div><div class="verdict-title">{label}</div>
<div class="verdict-lead">{bold(notes["headline"])}</div><div class="verdict-sub">{meaning}。</div></div></div>
<div class="score"><div class="score-num">{summary["composite"]:g}<small>/ 100</small></div>
<div class="score-side">{gauge(summary, STATES, ac.ZONES, "综合系数")}<p class="hint">综合系数，越高越危险。{compare_text(summary)}。{edge}</p></div></div>
<div class="tiles three">{pillar_tiles(summary, ac.ZONES)}</div>
<h3>一分钟结论</h3><ol class="takeaways">{numbered([(p["text"], p.get("detail")) for p in notes["points"]])}</ol>
{mover_cards(summary, comments, "系数")}{trend(summary["history"], ac.ZONES, "综合系数")}
<h3>接下来怎么看</h3><div class="cards three">{verdict_cards(notes["verdicts"])}</div>
<h3>八个指标</h3>{"".join(groups)}
<h3>接下来盯三件事</h3><ol class="takeaways three">{numbered([(w, None) for w in notes["watch"]])}</ol>
{method_details(summary, notes, rule_lines())}</section>
<footer>{DISCLAIMER}</footer></main></body></html>
"""


# Added to the GPU rental page's stylesheet, so both pages stay in one style.
CSS = """
b.z-calm{background:var(--good)}b.z-watch{background:#8fb339}b.z-alert{background:var(--warning)}b.z-danger{background:var(--critical)}
.score{display:flex;gap:22px;align-items:center;margin:4px 0 14px}.score-num{flex:none;font-size:46px;font-weight:680;line-height:1.1;font-variant-numeric:tabular-nums}
.score-num small{font-size:14px;font-weight:400;color:var(--muted);margin-left:6px}.score-side{flex:1;min-width:0}
.track{position:relative;display:flex;gap:2px;height:10px}.track b{border-radius:3px}
.track i{position:absolute;top:-5px;width:4px;height:20px;margin-left:-2px;border-radius:2px;background:var(--text);box-shadow:0 0 0 2px var(--surface)}.track i.was{opacity:.35}
.names{display:flex;margin-top:7px;font-size:12px;color:var(--muted)}.names span{text-align:center}
.tiles.three,.cards.three{grid-template-columns:repeat(3,minmax(0,1fr))}.price small{font-size:13px;font-weight:400;margin-left:8px}
.bar{height:6px;border-radius:3px;background:var(--line);overflow:hidden}.bar b{display:block;height:100%;border-radius:3px}
.inds{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.inds li{padding:11px 14px;border:1px solid var(--line);border-radius:10px;min-width:0}
.ind-top{display:flex;justify-content:space-between;align-items:baseline;gap:10px}.ind-name{font-size:14px;font-weight:600}.ind-value{flex:none;font-size:18px;font-variant-numeric:tabular-nums}
.ind-bar{display:flex;align-items:center;gap:10px;margin:4px 0;font-size:12px;color:var(--muted);white-space:nowrap}.ind-bar .bar{flex:1}
.inds p{margin:4px 0;font-size:14px}.inds small{display:block;color:var(--muted);font-size:12px;line-height:1.5;overflow-wrap:anywhere}
.trend{padding:14px 14px 8px;border:1px solid var(--line);border-radius:10px}.plot{position:relative;height:160px;margin:0 10px 0 30px}
.plot svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}.plot polyline{fill:none;stroke:var(--link);stroke-width:2;vector-effect:non-scaling-stroke;stroke-linejoin:round}
.plot i{position:absolute;width:8px;height:8px;margin:0 0 -4px -4px;border-radius:50%;background:var(--link);box-shadow:0 0 0 2px var(--surface)}
.plot span{position:absolute;left:0;right:0;height:0;border-top:1px dashed var(--line);font-size:11px;color:var(--muted);text-indent:-26px;line-height:0}
.ends{display:flex;justify-content:space-between;margin:8px 0 0 30px;font-size:12px;color:var(--muted)}
@media (max-width:760px){.tiles.three{grid-template-columns:repeat(3,minmax(0,1fr))}.cards.three,.inds{grid-template-columns:1fr}.score{gap:14px}.score-num{font-size:36px}.score-num small{display:block;margin:0}}
@media (max-width:480px){.price{font-size:21px}.price small{display:block;margin:0;font-size:12px}}
"""


# ----------------------------------------------------------------------- CLI

def write_report(out_dir: Path, prefix: str, summary: dict[str, Any], notes: dict[str, Any], states: States,
                 markdown: Renderer, page: Renderer, private: tuple[str, ...] = ()) -> None:
    """Compare with the previous snapshot, then write the matched set; ``private`` notes stay out of the snapshot."""
    day = notes["analysis_date"]
    before, views = base.previous_views(out_dir, day, prefix)
    for v in notes["verdicts"]:
        v["change"] = base.view_change(v["view"], views.get(v["target"]), VIEWS)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = base.unique_stem(out_dir, f"{prefix}-{day}")
    paths = {ext: out_dir / f"{stem}.{ext}" for ext in ("md", "html", "json")}
    paths["md"].write_text(markdown(summary, notes, paths["html"].name), encoding="utf-8")
    paths["html"].write_text(page(summary, notes, paths["md"].name), encoding="utf-8")
    ac.save_json(paths["json"], {
        "schema_version": 1, "analysis_date": day, "data_date": summary["as_of"], "state": summary["zone"],
        "state_label": states[summary["zone"]][0], "compared_with": before, "summary": summary,
        "notes": {k: v for k, v in notes.items() if k not in private}})
    for path in paths.values():
        print(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--notes", type=Path, required=True, help="agent-written notes JSON")
    parser.add_argument("--cache", type=Path, default=ac.DEFAULT_CACHE)
    parser.add_argument("--indicators", type=Path, default=ac.INDICATORS)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    try:
        notes = json.loads(args.notes.read_text(encoding="utf-8"))
        indicators, readings = ac.load_indicators(args.indicators), ac.load_readings(args.cache)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"无法读取输入：{exc}", file=sys.stderr)
        return 1
    errors = validate_notes(notes, indicators) if isinstance(notes, dict) else ["notes 必须是 JSON 对象"]
    if errors:
        print("notes 需要修改：\n" + "\n".join(f"- {e}" for e in errors), file=sys.stderr)
        return 1
    day = notes["analysis_date"]
    summary = ac.summarize(readings, indicators, day)
    if summary is None:
        print(f"{args.cache} 里没有 {day} 的完整读数，请先运行 ai_capex.py record", file=sys.stderr)
        return 1

    write_report(args.out_dir, PREFIX, summary, notes, STATES, render_markdown, render_html)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

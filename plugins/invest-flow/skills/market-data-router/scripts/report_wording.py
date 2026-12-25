#!/usr/bin/env python3
"""Wording gate for public monitor reports: state, dividing lines and history only.

The index and GPU reports summarize public data by fixed rules. They must not tell readers
what to do, take a market side, or present an estimate as a probability. Every renderer of
those reports calls :func:`require_clean` before writing, and the CLI checks finished files:

    python report_wording.py output/monitor/monitor-market-regime-SOX-2026-12-25.md
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from pathlib import Path

# Disclaimers name the very thing they deny ("不是买卖点"), so they are removed before matching.
# The gap stops at punctuation: "不是牛市，建议买入" keeps its second half.
DISCLAIMER = re.compile(
    r"(?:不是|不构成|不代表|不等于|不含|不提供|不作为|并非)[^，。；：！？、,;:!?\n|<>]{0,8}?"
    r"(?:买卖点|买卖信号|买入信号|卖出信号|买入点|卖出点|操作建议|投资建议|交易建议|买卖建议)"
)
# Describing what a named group of investors did is a fact, not advice.
THIRD_PARTY = re.compile(
    r"(?:对冲基金|投机资金|央行|机构|外资|北向资金|南向资金|散户|杠杆资金|量化基金|养老金|基金经理|伯克希尔|软银|套息资金|套息|ETF 资金)"
    r"(?:的|在|正在|已经|继续|持续|大幅|小幅|大举|集中|被迫|开始|净)*"
    r"(?:仓位|减仓|加仓|建仓|平仓|清仓|做多|做空|买入|卖出|追涨|追高|抄底|止损)"
)

RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("操作建议", re.compile(
        r"追涨|追空|追高|抄底|接飞刀|购物清单|逢低|逢高|高抛低吸|落袋为安|抢跑|保持在场|留意承接"
        r"|仓位(?!拥挤)|空仓|满仓|加仓|减仓|建仓|清仓|平仓|(?:平|持|加|新)空(?!间)|试仓|开仓|止损|止盈|加减仓"
        r"|做多|做空|禁买|禁空|不买|买回|买入|卖出|买点|卖点"
        r"|(?:以|注意|转为?|熊市|继续|先)防守|防守为主|持空/防守|停手|按原计划|按计划(?:买|卖|操作|执行)|按规矩"
        r"|(?:参考|操作|买卖|交易)建议|建议(?:买|卖|加|减|清|持|做|观望|关注|回避)|观望为主"
        r"|(?:参考|主|该|对应|规则|暂停)动作|动作\s*(?:[：:|为是]|</)|上方操作|该做什么|该怎么做"
    )),
    ("方向判断", re.compile(r"(?<!查)看(?:涨(?!幅|跌)|跌(?!幅)|平(?!均|台)|多(?!少|数|个|年)|空(?!间))|目标价|目标区间|目标位|战略转多")),
    ("概率估计", re.compile(
        r"合理区间|结局概率|大概率|小概率|概率(?:约|偏|较|很|更|不变|为|是|在|估计|修正|点估计)"
        r"|(?:升级|转牛|坐实|作废|反弹|见底|见顶|牛市|熊市)[^，。；\n|]{0,8}(?:概率|几率|可能性)"
        r"|(?:升级为(?:新)?牛市|反弹作废|转牛|作废率)\s*约?\s*[≈~]?\s*\d+(?:\.\d+)?\s*[%％]"
        r"|作废率|升级率|[一二三四五六七八九\d]\s*成(?:升级|作废|转牛|概率)"
    )),
)

TAGS = re.compile(r"<[^>]+>")
CODE_BLOCKS = re.compile(r"<style\b.*?</style>|<script>.*?</script>", re.S | re.I)


class WordingError(ValueError):
    """A report contains wording that must not reach readers."""


def _normalize(text: str) -> str:
    return re.sub(r"[ \t\u3000]+", " ", html.unescape(text).replace("**", "").replace("`", ""))


def find_banned(text: str) -> list[str]:
    """``类别「词」：上下文`` for each banned phrase in Markdown, HTML or JSON text."""
    text = CODE_BLOCKS.sub(" ", text)
    # Tags split phrases ("动作：<strong>") and also carry reader-visible title attributes.
    views = [text, TAGS.sub("", text)] if "<" in text else [text]
    found: dict[str, None] = {}
    for view in views:
        cleaned = THIRD_PARTY.sub("〔〕", DISCLAIMER.sub("〔〕", _normalize(view)))
        for label, pattern in RULES:
            for match in pattern.finditer(cleaned):
                start, end = max(0, match.start() - 14), match.end() + 14
                context = TAGS.sub("", cleaned[start:end]).replace("\n", " ").strip()
                found.setdefault(f"{label}「{match.group()}」：…{context}…")
    return list(found)


def require_clean(text: str, where: str) -> None:
    """Raise :class:`WordingError` listing every banned phrase, so one pass can fix them all."""
    problems = find_banned(text)
    if problems:
        raise WordingError(
            f"{where} 出现禁用措辞，报告只能陈述状态、分界和历史统计：\n" + "\n".join(f"- {p}" for p in problems)
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=Path, help="finished .md / .html / .json reports")
    args = parser.parse_args(argv)
    failed = False
    for path in args.files:
        try:
            problems = find_banned(path.read_text(encoding="utf-8"))
        except OSError as exc:
            problems = [f"无法读取：{exc}"]
        if problems:
            failed = True
            print(f"{path}\n" + "\n".join(f"  - {p}" for p in problems), file=sys.stderr)
    if not failed:
        print(f"{len(args.files)} 个文件没有禁用措辞")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

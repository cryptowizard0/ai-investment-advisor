from __future__ import annotations

import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILLS = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))
import report_wording as rw  # noqa: E402


class BannedWordingTests(unittest.TestCase):
    def test_every_phrase_from_the_old_reports_is_caught(self) -> None:
        for text in (
            "**动作：不追涨。**", "动作是按原计划", "| 动作 | 以防守为主 |", "参考建议：停止追空", "按反弹观察，控制仓位",
            "升级为新牛市约 70%（合理区间 60%～80%）", "大约七成升级成了真牛市", "升级为新牛市的概率偏高",
            "反弹作废率最低", "大概率见分晓", "| 内存链相对 GPU 链 | 看涨 |", "H100 租金看平", "买入窗口", "持空/防守，不买",
            "可小仓位试", "届时不接飞刀", "保持在场，不追高", "熊市主线不抢跑", "维持熊市防守",
        ):
            with self.subTest(text=text):
                self.assertTrue(rw.find_banned(text))

    def test_tags_and_tooltips_cannot_hide_a_phrase(self) -> None:
        for text in ("参考建<b>议</b>：<strong>停</strong>", '<td title="牛市 × PX → 暂停加仓">提示</td>', "不<strong>追涨</strong>"):
            with self.subTest(text=text):
                self.assertTrue(rw.find_banned(text))

    def test_disclaimers_and_facts_pass(self) -> None:
        for text in (
            "这些是固定规则算出的状态分界，不是买卖点。", "本报告不构成投资建议。", "估值偏低不是买入信号。", "本页不含操作建议。",
            "历史同类情形共 28 次，其中 12 次后来升级为牛市，15 次作废。", "收盘超过即确认升级为新牛市", "收盘跌破即反弹作废",
            "对冲基金减仓、日元套息平仓引发急跌", "ETF 资金大举抄底，单日大涨 15%", "估值与仓位拥挤", "央行加息概率上升",
            "近 120 个交易日", "查看跌幅和平均值", "看涨跌是不是全面共振", "看平均值", "上涨空间与新空间", "工厂按计划投产", "内存合同价预计上涨，显卡租金持平",
        ):
            with self.subTest(text=text):
                self.assertEqual(rw.find_banned(text), [])

    def test_a_disclaimer_does_not_excuse_the_advice_next_to_it(self) -> None:
        self.assertTrue(rw.find_banned("本报告不构成投资建议，但可以逢低买入"))
        self.assertTrue(rw.find_banned("不是牛市，建议买入"))

    def test_styles_and_scripts_are_not_report_text(self) -> None:
        self.assertEqual(rw.find_banned("<style>/* 仓位 */</style><script>// 止损</script><p>牛市</p>"), [])
        self.assertTrue(rw.find_banned('<script type="application/json">{"t":"止损"}</script>'))

    def test_cli_fails_on_the_bad_file_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = Path(tmp) / "good.md", Path(tmp) / "bad.md"
            good.write_text("牛市", encoding="utf-8")
            bad.write_text("控制仓位", encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(rw.main([str(good)]), 0)
                self.assertEqual(rw.main([str(good), str(bad)]), 1)
            self.assertIn("bad.md", err.getvalue())
            self.assertNotIn("good.md", err.getvalue())


class TemplateTests(unittest.TestCase):
    def test_report_templates_contain_no_banned_wording(self) -> None:
        for name in (
            "monitor-market-regime/assets/report-template.md",
            "monitor-nhnl-bottom/assets/report-template.md",
            "monitor-index-cycle/assets/monitor-index-cycle-bull-template.md",
            "monitor-index-cycle/assets/monitor-index-cycle-bear-template.md",
            "monitor-gpu-rental/assets/notes-template.json",
        ):
            with self.subTest(name=name):
                # {braces} hold instructions to the author, which may name what not to write.
                text = re.sub(r"\{\{.*?\}\}|\{[^{}]*\}", "", (SKILLS / name).read_text(encoding="utf-8")) \
                    if name.endswith(".md") else (SKILLS / name).read_text(encoding="utf-8")
                self.assertEqual(rw.find_banned(text), [])


if __name__ == "__main__":
    unittest.main()

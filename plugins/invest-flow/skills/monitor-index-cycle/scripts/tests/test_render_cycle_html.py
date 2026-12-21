import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import render_cycle_html as rh  # noqa: E402

BULL = """# 测试指数（TST）历史牛市周期

> **分析日期：2026-07-30；市场数据截至 2026-07-29 收盘（美东时间）。**
>
> **结论：当前仍是第（5）轮牛市。** 最新收盘较峰值回撤 **9.78%**。当前熊市确认线为 **21,675.12** 点。
>
> **当前位置：最新收盘 24,442.94（2026-07-29），较本轮最高收盘 27,093.90（2026-06-02）−9.78%；熊市确认线 21,675.12，还需下跌 11.32%。**

## 一分钟白话速读

1. **牛市还在，回调不到一成。** 细节一。
2. **红绿灯**：离熊市线还远。后面的细节。

## 牛市周期表

<!-- cycle-table:start -->
| 序号 | 起始日 | 终止日/当前最高日 | 持续天数 | 幅度 | 结束确认日 | 起始 P/E | 结束 P/E | 主要原因 |
|:--:|:--:|:--:|--:|--:|:--:|--:|--:|:--|
| (1) | 2001-01-02 | 2001-06-01 | 150 | +40.00% | 2001-07-01 | — | — | 降息反弹 [M1] |
| (3) | 2003-01-02 | 2007-10-01 | 1,733 | +160.00% | 2008-01-01 | — | — | 复苏 [M2][M3] |
| **(5，本轮至今)** | **2025-04-08** | **2026-06-02*** | **420** | **+77.46%** | **—** | **—** | **—** | **AI 投入 [M4]** |
| **历史均值** | — | — | **942** | **+100.00%** | — | — | — | 仅统计前 2 轮 |
<!-- cycle-table:end -->
"""

BEAR_LEGACY = """# 测试指数历史熊市周期（更新至 2026-07-28）

> **分析日期：2026-07-28；市场数据截至 2026-07-27 收盘。** 说明文字。

<!-- cycle-table:start -->
| 序号 | 起始日 | 终止日 | 持续天数 | 幅度 | 起始 P/E | 结束 P/E | 主要原因 |
|:--:|:--:|:--:|--:|--:|--:|--:|:--|
| (2) | 2001-06-01 | 2003-01-02 | 580 | 45% | — | — | 泡沫破裂 |
| (4) | 2007-10-01 | 2009-03-09 | 525 | 54% | — | — | 金融危机 |
<!-- cycle-table:end -->
"""


class ParseTests(unittest.TestCase):
    def test_bull_report_with_current_cycle(self) -> None:
        report = rh.parse_report(BULL)
        self.assertEqual(report["kind"], "bull")
        self.assertEqual(report["name"], "测试指数（TST）")
        self.assertEqual((report["analysis_date"], report["data_date"]), ("2026-07-30", "2026-07-29"))
        self.assertEqual(report["headline"], "当前仍是第（5）轮牛市。")
        self.assertEqual(report["confirm"], {"kind": "熊市", "level": "21,675.12"})
        self.assertEqual([c["current"] for c in report["cycles"]], [False, False, True])
        self.assertEqual(report["cycles"][1]["days"], 1733)
        self.assertEqual(report["cycles"][1]["cause"], "复苏")           # source refs stripped
        self.assertEqual(report["cycles"][2]["end"], "2026-06-02")       # bold/footnote star stripped
        self.assertEqual(report["mean"]["days"], 942)
        heads = [h for h, _ in report["takeaways"]]
        self.assertEqual(heads, ["牛市还在，回调不到一成。", "红绿灯：离熊市线还远。"])

    def test_current_position_line(self) -> None:
        pos = rh.parse_report(BULL)["position"]
        self.assertEqual((pos["close"], pos["date"]), (24442.94, "2026-07-29"))
        self.assertEqual((pos["extreme"], pos["extreme_date"]), (27093.90, "2026-06-02"))
        self.assertAlmostEqual(pos["offset"], -9.78)
        self.assertEqual((pos["confirm_kind"], pos["confirm"]), ("熊市", 21675.12))
        self.assertEqual((pos["need_dir"], pos["need"]), ("下跌", 11.32))
        # Extreme price is optional; without it the gauge undoes the 20% threshold.
        short = BULL.replace("较本轮最高收盘 27,093.90（2026-06-02）−9.78%", "较本轮最高收盘 −9.78%")
        pos = rh.parse_report(short)["position"]
        self.assertIsNone(pos["extreme"])
        self.assertIn("本轮最高收盘 27,093.90", rh.position_block(pos))
        # Absent line → no position block.
        self.assertIsNone(rh.parse_report(BULL.replace("当前位置", "其他"))["position"])
        self.assertEqual(rh.position_block(None), "")

    def test_takeaways_fall_back_to_conclusion_sentences(self) -> None:
        text = BULL.replace("## 一分钟白话速读", "## 其他")
        text = text.replace("1. **牛市还在", "牛市还在").replace("2. **红绿灯**", "红绿灯")
        heads = [h for h, _ in rh.parse_report(text)["takeaways"]]
        self.assertEqual(heads, ["最新收盘较峰值回撤 **9.78%**。", "当前熊市确认线为 **21,675.12** 点。"])

    def test_legacy_bear_table_signs_and_computed_mean(self) -> None:
        with self.assertRaisesRegex(ValueError, "结论"):
            rh.parse_report(BEAR_LEGACY)
        report = rh.parse_report(BEAR_LEGACY.replace(
            "> **分析日期", "> **结论：当前没有进行中的熊市。**\n> **分析日期"), "bear")
        self.assertEqual([c["amp"] for c in report["cycles"]], [-45.0, -54.0])
        self.assertAlmostEqual(report["mean"]["amp"], -49.5)
        self.assertAlmostEqual(report["mean"]["days"], 552.5)

    def test_missing_table_is_a_clear_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "cycle-table"):
            rh.parse_report("# 测试历史牛市周期\n\n> **结论：无。**\n")


PENDING_LINE = ("> **当前位置：最新收盘 10,194.41（2026-12-18），较本轮最高收盘 10,194.41（2026-12-18）0.00%；"
                "熊市确认线 8,155.53，还需下跌 20.00%；牛市待定：作废线 8,408.59，还需下跌 17.52%；"
                "坐实线 14,634.72，还需上涨 43.56%；坐实日 2027-05-19。**")
PENDING_BULL = "\n".join(
    PENDING_LINE if line.startswith("> **当前位置") else line for line in BULL.splitlines())


class PendingBullTests(unittest.TestCase):
    def test_pending_lines_parsed(self) -> None:
        pos = rh.parse_report(PENDING_BULL)["position"]
        self.assertEqual((pos["confirm_kind"], pos["confirm"]), ("熊市", 8155.53))
        self.assertEqual((pos["need_dir"], pos["need"]), ("下跌", 20.0))
        self.assertEqual(pos["pending"], {"void": 8408.59, "void_text": "8,408.59",
                                          "settle": 14634.72, "settle_text": "14,634.72",
                                          "settle_date": "2027-05-19"})
        self.assertIsNone(rh.parse_report(BULL)["position"]["pending"])

    def test_pending_gauge_spans_void_to_settle(self) -> None:
        block = rh.position_block(rh.parse_report(PENDING_BULL)["position"])
        self.assertIn("牛市待定", block)
        self.assertIn("作废线 8,408.59", block)
        self.assertIn("坐实线 14,634.72", block)
        self.assertIn("距作废线 <b>−17.5%</b>", block)
        self.assertIn("距坐实线 <b>+43.6%</b>", block)
        self.assertIn("坐实日 <b>2027-05-19</b>", block)

    def test_status_cards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bull.write_text(PENDING_BULL, encoding="utf-8")
            self.assertIn("牛市（待定）", rh.run(["--report", str(bull)]).read_text(encoding="utf-8"))
            bear = Path(tmp) / "monitor-index-cycle-bear-TST.md"
            bear.write_text(BEAR_LEGACY.replace(
                "> **分析日期", "> **结论：上一轮熊市可能还没走完。**\n" + PENDING_LINE + "\n> **分析日期"),
                encoding="utf-8")
            self.assertIn("熊市暂停：牛市待定", rh.run(["--report", str(bear)]).read_text(encoding="utf-8"))


class RenderTests(unittest.TestCase):
    def test_page_written_in_place_with_md_and_sibling_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bear = Path(tmp) / "monitor-index-cycle-bear-TST.md"
            bull.write_text(BULL, encoding="utf-8")
            out = rh.run(["--report", str(bull)])
            self.assertEqual(out.name, "monitor-index-cycle-bull-TST.html")
            page = out.read_text(encoding="utf-8")
            self.assertIn('href="monitor-index-cycle-bull-TST.md"', page)
            self.assertNotIn("看熊市表", page)                     # no sibling yet
            self.assertIn("牛市进行中", page)
            self.assertIn("本轮", page)
            self.assertIn("21,675.12", page)
            self.assertIn("当前位置", page)
            self.assertIn("最新 24,442.94", page)
            self.assertNotIn("https://", page)

            bear.write_text(BEAR_LEGACY.replace(
                "> **分析日期", "> **结论：当前没有进行中的熊市。**\n> **分析日期"), encoding="utf-8")
            again = rh.run(["--report", str(bull)])
            self.assertEqual(again, out)                          # overwritten in place
            self.assertIn('href="monitor-index-cycle-bear-TST.html"', again.read_text(encoding="utf-8"))
            bear_page = rh.run(["--report", str(bear)]).read_text(encoding="utf-8")
            self.assertIn("当前没有进行中的熊市", bear_page)
            self.assertIn("上一轮", bear_page)


if __name__ == "__main__":
    unittest.main()

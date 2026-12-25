import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import render_nhnl_html as rh  # noqa: E402

REPORT = """# 测试指数（TEST）NH-NL 宽度状态监控（2026-12-21）

- 分析日期：2026-12-21；行情数据截至：2026-12-18
- 样本：测试 共 40 只成分（口径日期 2026-12-17）

## 〇、一分钟白话速读

这套方法每天数人头。

1. **宽度已经转弱。** 新高家数连续三周归零。
2. **红绿灯**：周线蓝灯。日线绿灯。
3. 没有加粗的一句话结论。后面是细节。

## 一、状态判定：P6（名义）— 实质为 P0 熊市初段边缘

- 理由

## 五、两侧触发器（挂预警）

- **恶化路径**：前哨破位 → S1。状态转为 P1。
- **修复路径**：周比率 ≥ +0.357。状态转为 P5。
- **标签时钟**：2027-01-01 过期。
"""


def breadth_csv(path: Path, weeks: int = 60) -> Path:
    idx = pd.bdate_range("2025-10-06", periods=weeks * 5)
    nh = [2 if i < len(idx) - 20 else 0 for i in range(len(idx))]
    nl = [0 if i < len(idx) - 3 else 1 for i in range(len(idx))]
    frame = pd.DataFrame({
        "nh": nh, "nl": nl,
        "daily_nhnl": [h - l for h, l in zip(nh, nl)],
        "n_eligible": 40,
        "index_close": [100 + i * 0.1 for i in range(len(idx))],
    }, index=idx)
    frame["weekly_nhnl"] = frame["daily_nhnl"].rolling(5).sum()
    frame["weekly_ratio"] = (frame["daily_nhnl"] / 40).rolling(5).sum()
    frame.index.name = "Date"
    frame.to_csv(path)
    return path


class ParseReportTests(unittest.TestCase):
    def test_extracts_takeaways_state_and_triggers(self) -> None:
        parsed = rh.parse_report(REPORT)
        self.assertEqual(parsed["name"], "测试指数（TEST）")
        self.assertEqual(parsed["analysis_date"], "2026-12-21")
        self.assertEqual(parsed["data_date"], "2026-12-18")
        self.assertEqual(parsed["universe"], 40)
        self.assertEqual(parsed["state"], "P0")           # explicit 实质为 override
        self.assertEqual(parsed["nominal_state"], "P6")
        heads = [head for head, _ in parsed["takeaways"]]
        self.assertEqual(heads[0], "宽度已经转弱。")
        self.assertEqual(heads[1], "红绿灯：周线蓝灯。")      # short label absorbs a sentence
        self.assertEqual(heads[2], "没有加粗的一句话结论。")
        self.assertEqual([t["label"] for t in parsed["triggers"]],
                         ["恶化路径", "修复路径", "标签时钟"])
        self.assertEqual(parsed["triggers"][0]["text"], "前哨破位 → S1。")

    def test_single_state_has_no_nominal(self) -> None:
        parsed = rh.parse_report(REPORT.replace(
            "P6（名义）— 实质为 P0 熊市初段边缘", "NEUTRAL — 中性"))
        self.assertEqual(parsed["state"], "NEUTRAL")
        self.assertIsNone(parsed["nominal_state"])

    def test_codes_inside_state_name_are_not_an_override(self) -> None:
        # build_nhnl.py's own PX label mentions P6 and P0.
        parsed = rh.parse_report(REPORT.replace(
            "P6（名义）— 实质为 P0 熊市初段边缘",
            "PX — P6/P0 判定期（新高枯竭但零新低，等两侧触发器裁决）"))
        self.assertEqual(parsed["state"], "PX")
        self.assertIsNone(parsed["nominal_state"])

    def test_missing_takeaways_is_a_clear_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "白话速读"):
            rh.parse_report(REPORT.replace("一分钟白话速读", "摘要"))


class HelperTests(unittest.TestCase):
    def test_nice_ticks_cover_range_with_round_steps(self) -> None:
        ticks = rh.nice_ticks(6637, 14913)
        self.assertLessEqual(ticks[0], 6637)
        self.assertGreaterEqual(ticks[-1], 14913)
        self.assertEqual(ticks, [5000, 7500, 10000, 12500, 15000])

    def test_flat_price_series_still_renders(self) -> None:
        ticks = rh.nice_ticks(100, 100)
        self.assertLess(ticks[0], 100)
        self.assertGreater(ticks[-1], 100)
        self.assertGreater(rh.nice_ticks(0, 0)[-1], 0)
        idx = pd.date_range("2026-12-04", periods=3, freq="W-FRI")
        for weeks in (pd.DataFrame({"close": [100.0]}, index=idx[:1]),
                      pd.DataFrame({"close": [100.0] * 3}, index=idx)):
            self.assertIn("price-line", rh.price_chart("t", weeks, None))

    def test_weekly_frame_matches_build_script_aggregation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            daily = pd.read_csv(breadth_csv(Path(tmp) / "b.csv"),
                                index_col=0, parse_dates=True)
        weekly = rh.weekly_frame(daily)
        # first week holds only the day the 5-day ratio becomes valid, as in build_nhnl
        self.assertEqual(int(weekly["nh"].iloc[0]), 2)
        self.assertEqual(int(weekly["nh"].iloc[1]), 10)    # 5 days x 2 new highs
        self.assertEqual(int(weekly["nl"].iloc[-1]), 3)
        self.assertAlmostEqual(weekly["ratio"].iloc[-1], -3 / 40)


class RenderTests(unittest.TestCase):
    def test_writes_self_contained_page_linking_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "monitor" / "monitor-nhnl-bottom-TEST-2026-12-21.md"
            report.parent.mkdir()
            report.write_text(REPORT, encoding="utf-8")
            csv = breadth_csv(root / "nhnl_daily_TEST.csv")
            out = rh.run(["--report", str(report), "--breadth", str(csv)])
            self.assertEqual(out.name, "monitor-nhnl-bottom-TEST-2026-12-21.html")
            page = out.read_text(encoding="utf-8")
            self.assertIn('href="monitor-nhnl-bottom-TEST-2026-12-21.md"', page)
            self.assertIn("宽度转熊预警", page)
            self.assertIn("宽度确认线", page)
            self.assertNotIn("牛市确认线", page)
            self.assertIn("辅助 monitor-index-cycle", page)
            self.assertIn("脚本机械判定为 P6", page)
            self.assertIn("投降线", page)
            self.assertNotIn("http://", page.replace("http://www.w3.org", ""))
            self.assertNotIn("https://", page)

            again = rh.run(["--report", str(report), "--breadth", str(csv)])
            report.write_text(REPORT.replace("状态转为 P1", "届时不接飞刀"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "接飞刀"):
                rh.run(["--report", str(report), "--breadth", str(csv), "--output", str(root / "bad.html")])
            self.assertFalse((root / "bad.html").exists())
            self.assertEqual(again.name, "monitor-nhnl-bottom-TEST-2026-12-21(1).html")

    def test_breadth_csv_is_required(self) -> None:
        with self.assertRaises(SystemExit):
            rh.run(["--report", "a.md"])


if __name__ == "__main__":
    unittest.main()

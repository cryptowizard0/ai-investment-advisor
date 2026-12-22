import json
import sys
import warnings
from datetime import date, timedelta
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calculate_cycles as cc  # noqa: E402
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
                "熊市确认线 8,155.53，还需下跌 20.00%；反弹观察：作废线 8,408.59，还需下跌 17.52%；"
                "转牛线 14,634.72，还需上涨 43.56%；转牛观察日 2027-05-19。**")
PENDING_LINE_LEGACY = ("> **当前位置：最新收盘 10,194.41（2026-12-18），较本轮最高收盘 10,194.41（2026-12-18）0.00%；"
                       "熊市确认线 8,155.53，还需下跌 20.00%；牛市待定：作废线 8,408.59，还需下跌 17.52%；"
                       "坐实线 14,634.72，还需上涨 43.56%；坐实日 2027-05-19。**")
PENDING_BULL = "\n".join(
    PENDING_LINE if line.startswith("> **当前位置") else line for line in BULL.splitlines())
PENDING_BULL_LEGACY = "\n".join(
    PENDING_LINE_LEGACY if line.startswith("> **当前位置") else line for line in BULL.splitlines())


class PendingBullTests(unittest.TestCase):
    def test_pending_lines_parsed(self) -> None:
        for text in (PENDING_BULL, PENDING_BULL_LEGACY):
            pos = rh.parse_report(text)["position"]
            self.assertEqual((pos["confirm_kind"], pos["confirm"]), ("熊市", 8155.53))
            self.assertEqual((pos["need_dir"], pos["need"]), ("下跌", 20.0))
            self.assertEqual(pos["pending"], {"void": 8408.59, "void_text": "8,408.59",
                                              "settle": 14634.72, "settle_text": "14,634.72",
                                              "settle_date": "2027-05-19"})
        self.assertIsNone(rh.parse_report(BULL)["position"]["pending"])

    def test_pending_gauge_spans_void_to_settle(self) -> None:
        block = rh.position_block(rh.parse_report(PENDING_BULL)["position"])
        self.assertIn("反弹观察", block)
        self.assertIn("作废线 8,408.59", block)
        self.assertIn("转牛线 14,634.72", block)
        self.assertIn("距作废线 <b>−17.5%</b>", block)
        self.assertIn("距转牛线 <b>+43.6%</b>", block)
        self.assertIn("转牛观察日 <b>2027-05-19</b>", block)

    def test_status_card(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bull.write_text(PENDING_BULL, encoding="utf-8")
            page = rh.run(["--report", str(bull)]).read_text(encoding="utf-8")
            self.assertIn("反弹（牛市待确认）", page)
            self.assertIn("本轮反弹幅度", page)
            self.assertIn("天数：本轮反弹已走", page)
            self.assertNotIn("牛市（待定）", page)


BEAR_WITH_VOIDS = BEAR_LEGACY.replace(
    "> **分析日期", "> **结论：当前没有进行中的熊市。**\n> **分析日期") + """
## 作废的反弹

| 起涨日 | 见顶日 | 持续天数 | 涨幅 | 确认日 | 作废日 | 所在熊市 |
|:--:|:--:|--:|--:|:--:|:--:|:--:|
| 2002-02-05 | 2002-03-08 | 31 | +25.10% | 2002-03-01 | 2002-07-10 | (2) |
"""

PRICES = "date,close\n" + "\n".join(
    f"{d},{c}" for d, c in [("2001-01-02", 100), ("2001-06-01", 140), ("2002-02-05", 90),
                            ("2002-03-08", 112.59), ("2003-01-02", 77), ("2007-10-01", 200.2),
                            ("2009-03-09", 92.1), ("2025-04-08", 152.75), ("2026-06-02", 271.06),
                            ("2026-07-29", 244.43)])


class RenderTests(unittest.TestCase):
    def test_voided_rallies_parsed(self) -> None:
        self.assertEqual(rh.parse_voided(BEAR_WITH_VOIDS), [
            {"start": "2002-02-05", "end": "2002-03-08", "days": 31, "amp": 25.1, "void": "2002-07-10"}])
        self.assertEqual(rh.parse_voided(BULL), [])

    def test_combined_path_drops_kind(self) -> None:
        for kind in ("bull", "bear"):
            path = Path(f"out/monitor-index-cycle-{kind}-SOX-2026-12-22.md")
            self.assertEqual(rh.combined_path(path, kind), Path("out/monitor-index-cycle-SOX-2026-12-22.html"))
            legacy = Path(f"out/monitor-index-cycle-{kind}-SOX.md")
            self.assertEqual(rh.combined_path(legacy, kind), Path("out/monitor-index-cycle-SOX.html"))

    def test_unified_colon_data_date_header_parsed(self) -> None:
        unified = BULL.replace(
            "分析日期：2026-07-30；市场数据截至 2026-07-29 收盘（美东时间）。",
            "分析日期：2026-07-30；行情数据截至：2026-07-29。",
        )
        report = rh.parse_report(unified)
        self.assertEqual((report["analysis_date"], report["data_date"]), ("2026-07-30", "2026-07-29"))

    def test_one_page_for_both_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bear = Path(tmp) / "monitor-index-cycle-bear-TST.md"
            bull.write_text(BULL, encoding="utf-8")
            out = rh.run(["--report", str(bull)])
            self.assertEqual(out.name, "monitor-index-cycle-TST.html")
            page = out.read_text(encoding="utf-8")
            self.assertIn('href="monitor-index-cycle-bull-TST.md"', page)
            self.assertNotIn("monitor-index-cycle-bear-TST.md", page)   # no bear table yet
            self.assertIn("牛市进行中", page)
            self.assertIn("21,675.12", page)
            self.assertIn("最新 24,442.94", page)
            self.assertIn("全历史牛熊总图", page)
            self.assertNotIn("https://", page)

            bear.write_text(BEAR_WITH_VOIDS, encoding="utf-8")
            again = rh.run(["--report", str(bear)])                # either report gives the same page
            self.assertEqual(again, out)
            page = again.read_text(encoding="utf-8")
            self.assertIn('href="monitor-index-cycle-bull-TST.md"', page)
            self.assertIn('href="monitor-index-cycle-bear-TST.md"', page)
            self.assertIn("历次牛市", page)
            self.assertIn("历次熊市", page)
            self.assertIn("牛市进行中", page)                         # status comes from the running cycle
            self.assertIn("倒推", page)                               # no prices: chained turning points
            self.assertNotIn('class="void-mark"', page)

    def test_prices_draw_real_line_and_void_marks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bull.write_text(BULL, encoding="utf-8")
            (Path(tmp) / "monitor-index-cycle-bear-TST.md").write_text(BEAR_WITH_VOIDS, encoding="utf-8")
            prices = Path(tmp) / "prices.csv"
            prices.write_text(PRICES, encoding="utf-8")
            page = rh.run(["--report", str(bull), "--prices-file", str(prices)]).read_text(encoding="utf-8")
            self.assertIn('class="void-mark"', page)
            self.assertIn("作废的反弹", page)
            self.assertIn('class="pline bull"', page)
            self.assertIn('class="pline bear"', page)


class TakeawayTests(unittest.TestCase):
    PE = [(rh._day("2020-01-03") + timedelta(weeks=i), 10.0 + i) for i in range(30)]   # 10 … 39

    def test_days_line_counts_to_data_date_against_median(self) -> None:
        bull = rh.parse_report(BULL)
        head, detail = rh.days_takeaway(bull, None, False)
        # 2025-04-08 → 2026-07-29 = 477 days; completed bulls 150 / 1,733 → median 942.
        self.assertEqual(head, "天数：本轮牛市已走 477 天，历史中位数 942 天，走到约 51%。")
        self.assertIn("到暂定极值日 2026-06-02 为 420 天", detail)
        self.assertIsNone(rh.days_takeaway(None, None, False))

    def test_pe_line_places_latest_against_series_median(self) -> None:
        head, detail = rh.pe_takeaway(self.PE, "2026-07-29", "测试源")
        self.assertEqual(head, "估值：PE TTM 39.0 倍，高于 2020 年以来中位数 24.5 倍（处于 97% 分位）。")
        self.assertIn("测试源，2020-01-03 至", detail)
        self.assertIsNone(rh.pe_takeaway(self.PE, "2020-02-01", None))        # too few points by then
        self.assertIsNone(rh.pe_takeaway(None, "2026-07-29", None))

    def test_pe_line_uses_trailing_ten_year_window_by_default_and_supports_full_series(self) -> None:
        # 14+ years weekly: 2012-2016 low regime (15x), 2016-2026 higher regime (30x), latest 22x.
        start = rh._day("2012-01-06")
        long_pe = [
            (start + timedelta(weeks=i), 15.0 if i < 220 else 30.0)
            for i in range(758)
        ] + [(start + timedelta(weeks=758), 22.0)]

        head_10y, detail_10y = rh.pe_takeaway(long_pe, "2026-07-29", "测试源")
        self.assertEqual(head_10y, "估值：PE TTM 22.0 倍，低于 10 年中位数 30.0 倍（处于 0% 分位）。")
        self.assertIn("全样本自 2012-01-06 起中位数 30.0 倍（29% 分位）", detail_10y)

        head_all, detail_all = rh.pe_takeaway(long_pe, "2026-07-29", "测试源", percentile_years=0)
        self.assertEqual(head_all, "估值：PE TTM 22.0 倍，低于 2012 年以来中位数 30.0 倍（处于 29% 分位）。")
        self.assertNotIn("全样本自", detail_all)

        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bull.write_text(BULL, encoding="utf-8")
            pe_path = Path(tmp) / "pe.csv"
            pe_path.write_text(
                "date,pe\n" + "\n".join(f"{d.isoformat()},{v}" for d, v in long_pe),
                encoding="utf-8",
            )
            page_10y = rh.run(["--report", str(bull), "--pe-file", str(pe_path)]).read_text(encoding="utf-8")
            self.assertIn("低于 10 年中位数 30.0 倍（处于 0% 分位）", page_10y)
            page_all = rh.run(
                ["--report", str(bull), "--pe-file", str(pe_path), "--percentile-years", "0"]
            ).read_text(encoding="utf-8")
            self.assertIn("低于 2012 年以来中位数 30.0 倍（处于 29% 分位）", page_all)

    def test_rolling_percentile_ends_on_takeaway_rank_and_flags_short_windows(self) -> None:
        start = rh._day("2012-01-06")
        long_pe = [(start + timedelta(weeks=i), 15.0 if i < 220 else 30.0) for i in range(758)] \
            + [(start + timedelta(weeks=758), 22.0)]
        points = rh.pe_percentile_points(long_pe, "2026-07-29")
        self.assertEqual(points[0]["date"], start + timedelta(weeks=19))     # needs 20 observations
        self.assertTrue(points[0]["trunc"])                                   # sample shorter than 10 years
        self.assertFalse(points[-1]["trunc"])
        self.assertEqual(round(points[-1]["pct"]), 0)                         # same as "处于 0% 分位"
        self.assertEqual(points[-1]["date"], start + timedelta(weeks=758))
        self.assertFalse(any(p["trunc"] for p in rh.pe_percentile_points(long_pe, "2026-07-29", 0)))
        self.assertEqual(rh.pe_percentile_points(None, "2026-07-29"), [])

    def test_turning_points_rank_only_prior_observations_like_valuation_cell(self) -> None:
        obs_day = self.PE[25][0]                                              # P/E 35 observed here
        wed = obs_day + timedelta(days=5)
        segments = [
            {"kind": "bear", "seq": "(2)", "start": "2019-06-01", "end": obs_day.isoformat(), "current": False},
            {"kind": "bull", "seq": "(3)", "start": obs_day.isoformat(), "end": wed.isoformat(), "current": False},
            {"kind": "bear", "seq": "(4，本轮至今)", "start": wed.isoformat(), "end": self.PE[-1][0].isoformat(),
             "current": True},
        ]
        prices = [cc.PricePoint(obs_day, 100.0), cc.PricePoint(wed, 80.0)]
        trough, peak = rh.pe_turning_points(segments, self.PE, prices)        # running cycle skipped
        # Trough on an observation day: exact P/E 35, ranked among the 25 earlier readings 10…34.
        self.assertEqual((trough["kind"], trough["pe"], trough["est"], trough["pct"]), ("trough", 35.0, False, 100.0))
        # Peak between observations: 35 × 80/100 = 28 (≈), ranked among 26 readings 10…35 -> 18/26.
        self.assertEqual((peak["kind"], peak["est"]), ("peak", True))
        self.assertAlmostEqual(peak["pe"], 28.0)
        self.assertAlmostEqual(peak["pct"], 18 / 26 * 100)
        # Without prices the latest earlier observation is used as-is and flagged ≈.
        no_px = rh.pe_turning_points(segments, self.PE, None)[1]
        self.assertEqual((no_px["pe"], no_px["est"]), (35.0, True))

    def test_page_draws_percentile_chart_only_with_pe_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bull.write_text(BULL, encoding="utf-8")
            pe = Path(tmp) / "pe.csv"
            pe.write_text("date,pe\n" + "\n".join(f"{d.isoformat()},{v}" for d, v in self.PE), encoding="utf-8")
            page = rh.run(["--report", str(bull), "--pe-file", str(pe)]).read_text(encoding="utf-8")
            self.assertIn('<svg class="pe-pct"', page)
            self.assertIn("估值分位 · 滚动 10 年窗口", page)
            self.assertIn("最新 97%", page)                                    # matches the 估值 takeaway
            self.assertIn('"pts": [', page)
            no_pe = rh.run(["--report", str(bull)]).read_text(encoding="utf-8")
            self.assertNotIn('<svg class="pe-pct"', no_pe)

    def test_merge_replaces_keeps_or_appends(self) -> None:
        md = [("状态。", ""), ("天数：旧数字。", ""), ("估值：组合 P/E 快照。", "")]
        days, pe = ("天数：新数字。", "d"), ("估值：新 PE。", "p")
        self.assertEqual(rh.merge_takeaways(md, {"天数": days, "估值": pe}), [("状态。", ""), days, pe])
        # No P/E series: the report's own 估值 line stays.
        self.assertEqual(rh.merge_takeaways(md, {"天数": days}), [("状态。", ""), days, md[2]])
        # Report has neither line: computed ones are appended, P/E falls back to the missing note.
        self.assertEqual(rh.merge_takeaways([("状态。", "")], {"天数": days}),
                         [("状态。", ""), days, rh.PE_MISSING])

    def test_page_lists_computed_lines_and_stacks_bull_above_bear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bull.write_text(BULL, encoding="utf-8")
            (Path(tmp) / "monitor-index-cycle-bear-TST.md").write_text(BEAR_WITH_VOIDS, encoding="utf-8")
            pe = Path(tmp) / "pe.csv"
            pe.write_text("date,pe\n" + "\n".join(f"{d.isoformat()},{v}" for d, v in self.PE), encoding="utf-8")
            page = rh.run(["--report", str(bull), "--pe-file", str(pe), "--pe-source", "测试源"]).read_text(
                encoding="utf-8")
            self.assertIn("天数：本轮牛市已走 477 天", page)
            self.assertIn("估值：PE TTM 39.0 倍", page)
            self.assertNotIn(rh.PE_MISSING[0], page)
            self.assertLess(page.index('class="side bull"'), page.index('class="side bear"'))
            self.assertEqual(page.count('<div class="pair">'), 2)
            no_pe = rh.run(["--report", str(bull)]).read_text(encoding="utf-8")
            self.assertIn(rh.PE_MISSING[0], no_pe)

    def test_custom_threshold_and_guard_days_reflected_in_html(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            short = BULL.replace("较本轮最高收盘 27,093.90（2026-06-02）−9.78%", "较本轮最高收盘 −9.78%")
            bull.write_text(short, encoding="utf-8")
            page = rh.run(["--report", str(bull), "--threshold", "0.25", "--guard-days", "0"]).read_text(
                encoding="utf-8")
            self.assertIn("close-to-close 25%", page)
            self.assertIn("未启用失败反弹作废", page)
            self.assertNotIn("20%", page)
            # 21675.12 / (1 - 0.25) = 28900.16
            self.assertIn("本轮最高收盘 28,900.16", page)

    def test_malformed_position_line_emits_warning(self) -> None:
        broken = "\n".join(
            "> **当前位置：格式不完整。**" if line.startswith("> **当前位置") else line
            for line in BULL.splitlines()
        )
        with self.assertWarns(UserWarning):
            self.assertIsNone(rh.parse_position(broken))


class DecoupledCyclesJsonTests(unittest.TestCase):
    def _sample_result(self, threshold: float = 0.20, guard_days: int = 180) -> dict:
        # Bear 100 -> 60, failed rally 60 -> 76 (+26.7%), undercut to 50 (voids rally),
        # then pending bull 50 -> 65 (+30%, still below 100 and < guard_days).
        pts = [
            cc.PricePoint(date(2025, 1, 2), 100.0),
            cc.PricePoint(date(2025, 3, 3), 60.0),
            cc.PricePoint(date(2025, 4, 2), 76.0),
            cc.PricePoint(date(2025, 5, 2), 50.0),
            cc.PricePoint(date(2025, 6, 2), 65.0),
            cc.PricePoint(date(2025, 6, 10), 62.0),
        ]
        return cc.detect(pts, threshold=threshold, seed_kind="bear", guard_days=guard_days).to_dict()

    def test_cycles_json_renders_narrative_only_markdown_without_regexes(self) -> None:
        minimal_md = """# 测试指数（TST）历史牛市周期

> **分析日期：2025-06-11**
>
> **结论：当前处于反弹（牛市待确认）。**

## 一分钟白话速读

1. **反弹刚过阈值，仍在观察期。** 还没突破前高。
"""
        data = self._sample_result(threshold=0.25, guard_days=120)
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bull.write_text(minimal_md, encoding="utf-8")
            cjson = Path(tmp) / "cycles.json"
            cjson.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

            page = rh.run(["--report", str(bull), "--cycles-json", str(cjson)]).read_text(encoding="utf-8")

        self.assertIn("反弹（牛市待确认）", page)
        self.assertIn("作废线 50.00", page)
        self.assertIn("转牛线 100.00", page)
        self.assertIn("48.75", page)                                # 65 * (1 - 0.25)
        self.assertIn("close-to-close 25%", page)
        self.assertIn("120 天内失败的反弹作废", page)
        self.assertIn("峰谷收盘点位来自周期 JSON", page)
        self.assertIn('class="void-mark"', page)                    # voided rally plotted from JSON peak_close
        self.assertIn("历次牛市", page)
        self.assertIn("历次熊市", page)                              # synthesized from JSON without bear MD
        self.assertIn('href="monitor-index-cycle-bull-TST.md"', page)
        self.assertNotIn("monitor-index-cycle-bear-TST.md", page)   # no broken link to absent sibling MD

    def test_cycles_json_keeps_curated_md_causes_and_skips_regex_warnings(self) -> None:
        broken_pos_md = "\n".join(
            "> **当前位置：自由发挥的句子。**" if line.startswith("> **当前位置") else line
            for line in BULL.splitlines()
        )
        data = self._sample_result()
        with tempfile.TemporaryDirectory() as tmp:
            bull = Path(tmp) / "monitor-index-cycle-bull-TST.md"
            bull.write_text(broken_pos_md, encoding="utf-8")
            cjson = Path(tmp) / "cycles.json"
            cjson.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                page = rh.run(["--report", str(bull), "--cycles-json", str(cjson)]).read_text(encoding="utf-8")

        self.assertEqual(caught, [])                                # JSON bypasses fragile position regex
        self.assertIn("AI 投入", page)                               # curated cause from MD table preserved
        self.assertIn("作废线 50.00", page)                          # authoritative lines from JSON
        self.assertIn("数据截至 2025-06-10", page)


if __name__ == "__main__":
    unittest.main()

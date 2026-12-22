"""Tests for the index PE sensitivity report generator."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "generate_report.py"

ANCHORS = [
    (36.31, 0.0),
    (43.26, 20.0),
    (83.91, 50.0),
    (159.29, 80.0),
    (232.51, 98.07),
    (263.72, 100.0),
]


def load_generator_module():
    if not SCRIPT_PATH.exists():
        raise AssertionError(f"Generator script is missing: {SCRIPT_PATH}")

    spec = importlib.util.spec_from_file_location("index_pe_generate_report", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise AssertionError(f"Cannot load generator script: {SCRIPT_PATH}")

    module = importlib.util.module_from_spec(spec)
    # Dataclasses resolve annotations through sys.modules, so register first.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


TEMPLATE = "\n".join(
    [
        "# {{指数名}}({{代码}})指数估值敏感性分析",
        "数据源:{{数据源}}",
        "指标:{{指标}}",
        "日期:{{分析日期}}",
        "当前值:{{基准值}}",
        "当前分位:{{当前分位}}",
        "方法:{{分位方法}}",
        "## 敏感性表",
        "{{敏感性表格}}",
    ]
)


class ComputationTests(unittest.TestCase):
    def test_parse_moves_includes_zero_sorted_desc(self) -> None:
        generator = load_generator_module()
        self.assertEqual(
            generator.parse_moves("0.10,0.05,-0.05,-0.10"),
            [0.1, 0.05, 0.0, -0.05, -0.1],
        )

    def test_interp_percentile_between_anchors(self) -> None:
        generator = load_generator_module()
        # 209.26 sits between the 80% (159.29) and 98.07% (232.51) anchors.
        self.assertAlmostEqual(generator.interp_percentile(209.26, ANCHORS), 92.33, places=1)
        # Clamps outside the anchor range.
        self.assertEqual(generator.interp_percentile(10.0, ANCHORS), 0.0)
        self.assertEqual(generator.interp_percentile(999.0, ANCHORS), 100.0)

    def test_empirical_percentile_strict_rank(self) -> None:
        generator = load_generator_module()
        self.assertEqual(generator.empirical_percentile(25.0, [10, 20, 30, 40]), 50.0)
        # Shared definition with monitor-index-cycle: strictly below.
        self.assertEqual(generator.empirical_percentile(40.0, [10, 20, 30, 40]), 75.0)

    def test_parse_windows(self) -> None:
        generator = load_generator_module()
        self.assertEqual(generator.parse_windows("5,10,5"), [5.0, 10.0])
        self.assertEqual(generator.parse_windows("0"), [0.0])


class CreateReportTests(unittest.TestCase):
    def test_writes_table_and_numbers_duplicate_paths(self) -> None:
        generator = load_generator_module()

        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            template_path = output_dir / "template.md"
            template_path.write_text(TEMPLATE, encoding="utf-8")

            kwargs = dict(
                index_name="科创50",
                code="000688",
                source="理杏仁·整体法",
                metric="TTM P/E",
                window="5年",
                base=232.51,
                moves=generator.parse_moves("0.10,0.05,-0.05,-0.10"),
                report_date=date(2026, 7, 15),
                output_dir=output_dir,
                template_path=template_path,
                anchors=ANCHORS,
                current_pct=98.07,
            )

            first_path = generator.create_report(**kwargs)
            second_path = generator.create_report(**kwargs)

            self.assertEqual(first_path.name, "monitor-index-valuation-000688-2026-07-15.md")
            self.assertEqual(second_path.name, "monitor-index-valuation-000688-2026-07-15(1).md")

            text = first_path.read_text(encoding="utf-8")
            self.assertIn("科创50(000688)指数估值敏感性分析", text)
            self.assertIn("当前分位:5年 98.1%", text)
            # Current row is bolded with the base multiple.
            self.assertIn("**232.5**", text)
            # +10% row: 232.51 * 1.10 = 255.8 -> ~99.5 percentile.
            self.assertIn("255.8", text)
            self.assertIn("99.5%", text)
            # -10% row: 232.51 * 0.90 = 209.3 -> ~92.3 percentile, delta vs current.
            self.assertIn("209.3", text)
            self.assertIn("92.3%", text)
            self.assertIn("-5.7pt", text)

    def test_percentile_placeholder_without_source(self) -> None:
        generator = load_generator_module()

        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            template_path = output_dir / "template.md"
            template_path.write_text(TEMPLATE, encoding="utf-8")

            path = generator.create_report(
                index_name="纳斯达克100",
                code="NDX",
                source="Choice",
                metric="TTM P/E",
                window="5年",
                base=37.0,
                moves=generator.parse_moves("0.05,-0.05"),
                report_date=date(2026, 7, 14),
                output_dir=output_dir,
                template_path=template_path,
            )
            text = path.read_text(encoding="utf-8")
            self.assertIn("monitor-index-valuation-NDX-2026-07-14.md", path.name)
            self.assertIn("待填写", text)

    def test_series_mode_reports_each_window_and_second_ruler(self) -> None:
        generator = load_generator_module()
        iv = generator.iv
        # 12 years of weekly P/E: a slow climb from 10 to ~40, last value 20.
        start = date(2014, 1, 3)
        values = [10.0 + i * 0.05 for i in range(12 * 52)] + [20.0]
        series = iv.Series([start + timedelta(weeks=i) for i in range(len(values))], values)
        pb = iv.Series(series.dates, [2.0 + i * 0.01 for i in range(len(values))])

        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            template_path = output_dir / "template.md"
            template_path.write_text(TEMPLATE + "\n截至:{{数据截至}}\n{{第二把尺}}", encoding="utf-8")
            report_date = series.dates[-1] + timedelta(days=3)

            path = generator.create_report(
                index_name="费城半导体",
                code="SOX",
                source="StockCheck（供应商指数级）",
                metric="TTM P/E",
                base=None,
                moves=generator.parse_moves("0.05,-0.05"),
                report_date=report_date,
                output_dir=output_dir,
                template_path=template_path,
                windows=[5.0, 10.0],
                series=series,
                alt=generator.AltRuler(pb, "P/B", "StockCheck"),
            )
            text = path.read_text(encoding="utf-8")

        cutoff = series.dates[-1]
        five = iv.windowed_percentile(20.0, series, cutoff, 5).percentile
        ten = iv.windowed_percentile(20.0, series, cutoff, 10).percentile
        self.assertIn(f"当前分位:5 年 {five:.1f}%；10 年 {ten:.1f}%", text)
        self.assertIn("| 情景 | TTM P/E | 5 年分位 | 较现在 | 10 年分位 | 较现在 |", text)
        self.assertIn(f"截至:{cutoff.isoformat()}", text)  # series date, not report date
        self.assertIn("**20.0**", text)  # base defaults to the latest observation
        self.assertIn("指标：P/B", text)
        self.assertIn("| 情景 | P/B |", text)

    def test_series_mode_rejects_override_and_missing_source(self) -> None:
        generator = load_generator_module()
        iv = generator.iv
        series = iv.Series([date(2026, 1, 2) + timedelta(weeks=i) for i in range(30)],
                           [20.0 + i for i in range(30)])
        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            template_path = output_dir / "template.md"
            template_path.write_text(TEMPLATE, encoding="utf-8")
            common = dict(index_name="纳斯达克100", code="NDX", metric="TTM P/E", base=None,
                          moves=[0.0], report_date=date(2026, 12, 31), output_dir=output_dir,
                          template_path=template_path, series=series)
            with self.assertRaises(ValueError):
                generator.create_report(source="s", current_pct=50.0, **common)
            with self.assertRaises(ValueError):
                generator.create_report(source=None, **common)

    def test_load_cached_reads_source_from_metadata(self) -> None:
        generator = load_generator_module()
        iv = generator.iv
        with tempfile.TemporaryDirectory() as tmpdir:
            cache = Path(tmpdir)
            series = iv.Series([date(2026, 1, 2), date(2026, 1, 9)], [20.0, 21.0])
            iv.store(cache, "NDX", "pe", series, source="StockCheck",
                     caliber="供应商指数级", frequency="周度", url=None)
            loaded, source = generator.load_cached(str(cache / "NDX-pe.csv"), None, date(2026, 1, 5))
        self.assertEqual(loaded.values, [20.0])  # truncated to the analysis date
        self.assertIn("StockCheck（供应商指数级；周度，截至 2026-01-09）", source)

    def test_series_mode_defaults_to_ten_year_uppercase_code_and_index_close(self) -> None:
        generator = load_generator_module()
        iv = generator.iv
        start = date(2014, 1, 3)
        values = [10.0 + i * 0.05 for i in range(12 * 52)] + [20.0]
        series = iv.Series([start + timedelta(weeks=i) for i in range(len(values))], values)
        real_template = Path(__file__).resolve().parents[2] / "references" / "report-template.md"

        with tempfile.TemporaryDirectory() as tmpdir:
            path = generator.create_report(
                index_name="费城半导体",
                code="sox",
                source="StockCheck（供应商指数级）",
                metric="TTM P/E",
                base=None,
                moves=generator.parse_moves("0.10,-0.10"),
                report_date=series.dates[-1] + timedelta(days=3),
                output_dir=Path(tmpdir),
                template_path=real_template,
                series=series,
                index_close=10000.0,
            )
            text = path.read_text(encoding="utf-8")

        cutoff = series.dates[-1]
        ten = iv.windowed_percentile(20.0, series, cutoff, 10).percentile
        self.assertEqual(path.name, f"monitor-index-valuation-SOX-{(cutoff + timedelta(days=3)).isoformat()}.md")
        self.assertIn(f"- 分析日期：{(cutoff + timedelta(days=3)).isoformat()}；估值数据截至：{cutoff.isoformat()}", text)
        self.assertIn(f"- 基准指数收盘：10,000.00（{cutoff.isoformat()}）", text)
        self.assertIn(f"当前分位：10 年 {ten:.1f}%", text)
        self.assertIn("| 情景 | 对应点位 | TTM P/E | 10 年分位 | 较现在 |", text)
        self.assertIn("| 指数 +10% | 11,000.00 | 22.0 |", text)
        self.assertIn("| **10,000.00** | **20.0** |", text)
        self.assertIn("| 指数 −10% | 9,000.00 | 18.0 |", text)

    def test_validates_inputs(self) -> None:
        generator = load_generator_module()

        with tempfile.TemporaryDirectory() as tmpdir:
            output_dir = Path(tmpdir)
            template_path = output_dir / "template.md"
            template_path.write_text(TEMPLATE, encoding="utf-8")

            with self.assertRaises(ValueError):
                generator.create_report(
                    index_name="",
                    code="000688",
                    source="s",
                    metric="TTM P/E",
                    window="5年",
                    base=232.51,
                    moves=[0.0],
                    report_date=date(2026, 7, 15),
                    output_dir=output_dir,
                    template_path=template_path,
                    anchors=ANCHORS,
                )

            with self.assertRaises(ValueError):
                generator.create_report(
                    index_name="科创50",
                    code="000688",
                    source="s",
                    metric="TTM P/E",
                    window="5年",
                    base=0.0,
                    moves=[0.0],
                    report_date=date(2026, 7, 15),
                    output_dir=output_dir,
                    template_path=template_path,
                    anchors=ANCHORS,
                )


if __name__ == "__main__":
    unittest.main()

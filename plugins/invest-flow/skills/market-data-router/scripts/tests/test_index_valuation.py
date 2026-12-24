"""Tests for the shared index valuation cache and percentile definition."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import index_valuation as iv  # noqa: E402


def weekly(start: date, values: list[float]) -> iv.Series:
    return iv.Series([start + timedelta(weeks=i) for i in range(len(values))], values)


class PercentileTests(unittest.TestCase):
    def test_percentile_rank_is_strictly_below(self) -> None:
        self.assertEqual(iv.percentile_rank(25.0, [10, 20, 30, 40]), 50.0)
        # The value itself is in the sample but does not count as "below".
        self.assertEqual(iv.percentile_rank(40.0, [10, 20, 30, 40]), 75.0)
        self.assertEqual(iv.percentile_rank(5.0, [10, 20]), 0.0)
        with self.assertRaises(ValueError):
            iv.percentile_rank(1.0, [])

    def test_too_few_observations_gives_none(self) -> None:
        series = weekly(date(2026, 1, 2), [float(v) for v in range(1, 20)])  # 19 obs
        self.assertIsNone(iv.windowed_percentile(10.0, series, series.dates[-1], 10))
        longer = weekly(date(2026, 1, 2), [float(v) for v in range(1, 21)])  # 20 obs
        self.assertIsNotNone(iv.windowed_percentile(10.0, longer, longer.dates[-1], 10))

    def test_window_trims_by_calendar_years(self) -> None:
        # 15 years of weekly data: values rise 1 per week.
        series = weekly(date(2010, 1, 1), [float(v) for v in range(1, 15 * 52 + 1)])
        end = series.dates[-1]
        latest = series.values[-1]
        five = iv.windowed_percentile(latest, series, end, 5)
        ten = iv.windowed_percentile(latest, series, end, 10)
        full = iv.windowed_percentile(latest, series, end, 0)
        self.assertGreater(five.window_start, ten.window_start)
        self.assertEqual(full.window_start, series.dates[0])
        self.assertFalse(ten.truncated)
        # Latest is the maximum, so everything else in the window is below it.
        self.assertAlmostEqual(five.percentile, (five.observations - 1) / five.observations * 100)

    def test_include_end_controls_the_end_observation(self) -> None:
        series = weekly(date(2026, 1, 2), [float(v) for v in range(1, 31)])
        end = series.dates[-1]
        with_end = iv.windowed_percentile(100.0, series, end, 10, include_end=True)
        without_end = iv.windowed_percentile(100.0, series, end, 10, include_end=False)
        self.assertEqual(with_end.observations, 30)
        self.assertEqual(without_end.observations, 29)

    def test_short_sample_is_flagged_and_labelled(self) -> None:
        series = weekly(date(2022, 1, 7), [float(v) for v in range(1, 120)])
        ranked = iv.windowed_percentile(50.0, series, series.dates[-1], 10)
        self.assertTrue(ranked.truncated)
        self.assertEqual(iv.window_label(10, ranked), "2022 年以来")
        self.assertEqual(iv.window_label(5), "5 年")
        self.assertEqual(iv.window_label(0), "全样本")

    def test_percentile_value_aligns_with_percentile_rank(self) -> None:
        sample = [10.0, 20.0, 30.0, 40.0]
        self.assertEqual(iv.percentile_value(sample, 0.0), 10.0)
        self.assertEqual(iv.percentile_value(sample, 25.0), 20.0)
        self.assertEqual(iv.percentile_value(sample, 50.0), 30.0)
        self.assertEqual(iv.percentile_value(sample, 75.0), 40.0)
        self.assertEqual(iv.percentile_value(sample, 100.0), 40.0)
        for pct in (25.0, 50.0, 75.0):
            self.assertEqual(iv.percentile_rank(iv.percentile_value(sample, pct), sample), pct)
        with self.assertRaises(ValueError):
            iv.percentile_value([], 50.0)
        with self.assertRaises(ValueError):
            iv.percentile_value(sample, 101.0)

    def test_windowed_quantiles_respects_min_observations(self) -> None:
        short = weekly(date(2026, 1, 2), [float(v) for v in range(1, 20)])
        self.assertIsNone(iv.windowed_quantiles(short, short.dates[-1], 10))
        ok = weekly(date(2026, 1, 2), [float(v) for v in range(1, 21)])
        qs = iv.windowed_quantiles(ok, ok.dates[-1], 10)
        self.assertEqual(qs, {25.0: 6.0, 50.0: 11.0, 75.0: 16.0})


class LoadSeriesTests(unittest.TestCase):
    def test_picks_column_skips_blanks_and_truncates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.csv"
            path.write_text(
                "date,pe,pb\n2026-01-02,20.5,3\n2026-01-09,,3.1\n"
                "2026-01-16,-4,3.2\n2026-01-23,21,3.3\n2026-02-06,22,3.4\n",
                encoding="utf-8",
            )
            pe = iv.load_series(path)  # first non-date column
            self.assertEqual(pe.values, [20.5, 21.0, 22.0])
            pb = iv.load_series(path, "pb", as_of=date(2026, 1, 23))
            self.assertEqual(pb.values, [3.0, 3.1, 3.2, 3.3])
            with self.assertRaises(ValueError):
                iv.load_series(path, "ps")

    def test_latest_on_or_before(self) -> None:
        series = weekly(date(2026, 1, 2), [1.0, 2.0, 3.0])
        self.assertEqual(series.latest(date(2026, 1, 12)), (date(2026, 1, 9), 2.0))
        self.assertIsNone(series.latest(date(2025, 12, 31)))


class StockCheckTests(unittest.TestCase):
    HTML = (
        "<script>window.__SSG_CHART__ = "
        + json.dumps({
            "3Y": {"dates": ["2026-01-02"], "pe": [20.0], "pb": [3.0]},
            "20Y": {
                "dates": ["2025-12-19", "2025-12-26", "2026-01-02"],
                "pe": [None, 19.0, 20.0],
                "pb": [2.8, 2.9, 3.0],
                "refs": {},
            },
        })
        + ";</script>"
    )

    def test_parse_uses_longest_window_and_drops_nulls(self) -> None:
        parsed = iv.parse_stockcheck(self.HTML)
        self.assertEqual(parsed["pe"].dates, [date(2025, 12, 26), date(2026, 1, 2)])
        self.assertEqual(parsed["pb"].values, [2.8, 2.9, 3.0])

    def test_parse_rejects_pages_without_payload(self) -> None:
        with self.assertRaises(ValueError):
            iv.parse_stockcheck("<html>nothing</html>")

    def test_store_merges_and_writes_meta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            first = weekly(date(2026, 1, 2), [10.0, 11.0])
            second = iv.Series([date(2026, 1, 9), date(2026, 1, 16)], [11.5, 12.0])
            kwargs = dict(source="StockCheck", caliber="vendor", frequency="周度", url=None)
            iv.store(cache, "sox", "pe", first, **kwargs)
            merged = iv.store(cache, "SOX", "pe", second, **kwargs)
            self.assertEqual(merged.values, [10.0, 11.5, 12.0])  # new wins on overlap
            meta = json.loads((cache / "SOX.meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["metrics"]["pe"]["end"], "2026-01-16")
            self.assertEqual(iv.meta_for_series_file(cache / "SOX-pe.csv")["code"], "SOX")
            self.assertIn("截至 2026-01-16", iv.describe_source(meta, "pe"))

    def test_store_refuses_to_mix_calibers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            series = weekly(date(2026, 1, 2), [10.0])
            iv.store(cache, "SOX", "pe", series, source="a", caliber="vendor",
                     frequency="周度", url=None)
            with self.assertRaises(ValueError):
                iv.store(cache, "SOX", "pe", series, source="b", caliber="整体法",
                         frequency="周度", url=None)


class SharedWriteTests(unittest.TestCase):
    def test_import_is_refused_while_another_refresh_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache, source = Path(tmp) / "cache", Path(tmp) / "pe.csv"
            source.write_text("date,pe\n2026-01-02,20\n", encoding="utf-8")
            argv = ["import", "--code", "SOX", "--metric", "pe", "--file", str(source),
                    "--source", "s", "--caliber", "c", "--cache-dir", str(cache)]
            with iv.cache_paths.refresh_lock(cache):
                self.assertEqual(iv.main(argv), 2)
            self.assertFalse((cache / "SOX-pe.csv").exists())
            self.assertEqual(iv.main(argv), 0)
            self.assertEqual([p.name for p in cache.glob(".*.tmp")], [])


if __name__ == "__main__":
    unittest.main()

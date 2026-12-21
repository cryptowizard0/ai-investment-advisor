import csv
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_DIR))

from calculate_cycles import PricePoint, detect  # noqa: E402
from pe_decompose import (  # noqa: E402
    Closes,
    PeSeries,
    classify_bear,
    decompose_cycle,
    implied_earnings_change,
    implied_earnings_series,
    load_pe,
    run,
    smoothed_change,
    valuation_cell,
)


def weekly(start: date, values: list[float]) -> PeSeries:
    return PeSeries([start + timedelta(weeks=i) for i in range(len(values))], values)


class DecomposeTests(unittest.TestCase):
    def test_implied_earnings_change(self):
        # Price -40% while P/E halves -> earnings +20%.
        self.assertAlmostEqual(implied_earnings_change(-40.0, -50.0), 20.0)

    def test_bear_type_cutoff(self):
        self.assertEqual(classify_bear(-9.9), "估值杀")
        self.assertEqual(classify_bear(-10.1), "盈利杀")

    def test_decompose_rescales_earlier_observation_to_turning_close(self):
        # P/E observed the Friday before each turn; the turn closes are lower.
        points = [PricePoint(date(2026, 1, 2), 110.0), PricePoint(date(2026, 1, 5), 100.0),
                  PricePoint(date(2026, 2, 27), 66.0), PricePoint(date(2026, 3, 2), 60.0),
                  PricePoint(date(2026, 3, 30), 75.0)]
        bear = detect(points[1:], seed_kind="bear").cycles[0]
        pe = PeSeries([date(2026, 1, 2), date(2026, 2, 27)], [44.0, 22.0])

        row = decompose_cycle(bear, pe, Closes.of(points), max_gap_days=10)

        # earnings 110/44 = 2.5 and 66/22 = 3.0; P/E at turns 100/2.5, 60/3.
        self.assertEqual((row["start_pe"], row["end_pe"]), (40.0, 20.0))
        self.assertTrue(row["start_pe_estimated"] and row["end_pe_estimated"])
        self.assertAlmostEqual(row["pe_change_pct"], -50.0)
        self.assertAlmostEqual(row["earnings_change_pct"], 20.0)
        self.assertEqual(row["type"], "估值杀")
        self.assertIsNone(decompose_cycle(bear, pe, Closes.of(points), max_gap_days=1)["start_pe"])

    def test_smoothed_change(self):
        series = [(date(2026, 1, 1) + timedelta(weeks=i), 100.0 + i) for i in range(20)]
        # last 3 = 117..119 (mean 118); 13 weeks earlier 104..106 (mean 105)
        self.assertAlmostEqual(smoothed_change(series), round((118 / 105 - 1) * 100, 2))
        self.assertIsNone(smoothed_change(series[:10]))

    def test_smoothed_change_uses_calendar_weeks_for_daily_and_monthly_series(self):
        # Daily observations growing +1 per week: 13-week change must compare
        # trailing 3 weeks against 13 weeks earlier, not 13 trading days earlier.
        daily = [(date(2026, 1, 1) + timedelta(days=i), 100.0 + i / 7.0) for i in range(140)]
        now_mean = 100.0 + 129.0 / 7.0
        then_mean = 100.0 + 38.0 / 7.0
        self.assertAlmostEqual(smoothed_change(daily), round((now_mean / then_mean - 1) * 100, 2))

        # Monthly observations lack weekly resolution for a 3-week rolling window.
        monthly = [(date(2025 + (m // 12), (m % 12) + 1, 1), 100.0 + m) for m in range(18)]
        self.assertIsNone(smoothed_change(monthly))

    def test_implied_earnings_series_ignores_pe_after_latest_price(self):
        prices = [PricePoint(date(2026, 1, 2), 100.0), PricePoint(date(2026, 1, 9), 110.0)]
        # 2026-01-12 is within max_gap_days=10 of 2026-01-09 but after the latest price.
        pe = PeSeries([date(2026, 1, 2), date(2026, 1, 9), date(2026, 1, 12)], [20.0, 22.0, 50.0])

        series = implied_earnings_series(prices, pe, max_gap_days=10)

        self.assertEqual([d for d, _ in series], [date(2026, 1, 2), date(2026, 1, 9)])


class ValuationCellTests(unittest.TestCase):
    def _pending_bull(self):
        start = date(2026, 1, 5)
        closes = [100.0, 60.0, 75.0]
        return [PricePoint(start + timedelta(weeks=i * 10), c) for i, c in enumerate(closes)]

    def test_reset_cell_when_pe_low_and_earnings_hold(self):
        points = self._pending_bull()
        result = detect(points, seed_kind="bear")
        # Flat at 40 until the bear starts, then down to 20 at the trough
        # (price -40%, P/E -50% -> implied earnings +20%).
        first = points[1].date - timedelta(weeks=59)
        values = [40.0] * 49 + [40.0 - i * 2.0 for i in range(11)] + [22.0] * 10
        pe = weekly(first, values)

        cell = valuation_cell(result, pe, points, max_gap_days=10, percentile_years=10)

        self.assertEqual(cell["stage"], "pending")
        self.assertEqual(cell["cell"], "估值已重置")
        self.assertEqual(cell["percentile_window_start"], first.isoformat())

    def test_earnings_bear_cell(self):
        points = self._pending_bull()
        result = detect(points, seed_kind="bear")
        first = points[0].date - timedelta(weeks=40)
        # P/E barely moves while price falls 40% -> earnings collapse.
        pe = weekly(first, [20.0] * 61 + [19.0] * 20)

        cell = valuation_cell(result, pe, points, max_gap_days=10, percentile_years=10)

        self.assertEqual(cell["cell"], "盈利杀")

    def test_no_cell_for_bear(self):
        points = [PricePoint(date(2026, 1, 1), 100.0), PricePoint(date(2026, 2, 1), 70.0)]
        result = detect(points, seed_kind="bear")
        self.assertIsNone(valuation_cell(result, weekly(date(2025, 1, 1), [20.0] * 60),
                                         points, 10, 10))

    def test_percentile_zero_years_uses_full_prior_history(self):
        pe = weekly(date(2012, 1, 6), [15.0] * 220 + [30.0] * 540)
        as_of = pe.dates[-1] + timedelta(weeks=1)
        pct_10y, start_10y = pe.percentile(22.0, as_of, years=10)
        pct_all, start_all = pe.percentile(22.0, as_of, years=0)
        self.assertEqual(pct_10y, 0.0)
        self.assertGreater(start_10y, date(2016, 1, 1))
        self.assertAlmostEqual(pct_all, 220 / 760 * 100, places=2)
        self.assertEqual(start_all, date(2012, 1, 6))


class CliTests(unittest.TestCase):
    def test_markdown_end_to_end(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            prices, pe = Path(temp_dir) / "p.csv", Path(temp_dir) / "pe.csv"
            with prices.open("w", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["date", "close"])
                for day, close in (("2026-01-02", 100), ("2026-03-02", 60), ("2026-04-01", 75)):
                    writer.writerow([day, close])
            with pe.open("w", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["Date", "PE"])
                writer.writerow(["2026-01-02", "40"])
                writer.writerow(["2026-02-27", ""])
                writer.writerow(["2026-03-02", "20"])
            self.assertEqual(load_pe(pe, pe_column="PE").values, [40.0, 20.0])

            out = run(["--prices-file", str(prices), "--pe-file", str(pe),
                       "--pe-column", "PE", "--seed-kind", "bear"])

        self.assertIn("| 熊市 | 2026-01-02 | 2026-03-02 | -40.00% | 40.0 | 20.0 | -50.0% | +20.0% | 估值杀 |", out)
        self.assertIn("| 反弹（待确认） | 2026-03-02 | 2026-04-01 |", out)
        self.assertIn("本轮反弹（牛市待确认）的估值格：", out)

    def test_load_pe_honors_as_of_and_rejects_duplicate_dates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            pe = Path(temp_dir) / "pe.csv"
            with pe.open("w", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["date", "pe"])
                writer.writerow(["2026-01-02", "40"])
                writer.writerow(["2026-01-09", "35"])
                writer.writerow(["2026-01-16", "30"])
            truncated = load_pe(pe, as_of=date(2026, 1, 9))
            self.assertEqual(truncated.dates, [date(2026, 1, 2), date(2026, 1, 9)])

            dup = Path(temp_dir) / "dup.csv"
            with dup.open("w", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["date", "pe"])
                writer.writerow(["2026-01-02", "40"])
                writer.writerow(["2026-01-02", "41"])
            with self.assertRaisesRegex(ValueError, "duplicate P/E date"):
                load_pe(dup)


if __name__ == "__main__":
    unittest.main()

import csv
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(SCRIPT_DIR))

from calculate_cycles import (  # noqa: E402
    PricePoint,
    detect,
    detect_cycles,
    load_prices,
    rally_history,
    rally_history_text,
    render_markdown,
)

# Wind SOX.GI bull/bear table supplied by the user (2000-01-03..2025-10-21):
# kind, start, end, calendar days, amplitude rounded to whole percent.
SOX_REFERENCE = [
    ("bear", "2000-03-10", "2002-10-09", 943, -84),
    ("bull", "2002-10-09", "2002-11-27", 49, 78),
    ("bear", "2002-11-27", "2003-02-07", 72, -32),
    ("bull", "2003-02-07", "2004-01-12", 339, 115),
    ("bear", "2004-01-12", "2004-09-08", 240, -37),
    ("bull", "2004-09-08", "2006-01-27", 506, 56),
    ("bear", "2006-01-27", "2006-07-21", 175, -30),
    ("bull", "2006-07-21", "2007-07-17", 361, 42),
    ("bear", "2007-07-17", "2008-11-20", 492, -69),
    ("bull", "2008-11-20", "2010-04-26", 522, 134),
    ("bear", "2010-04-26", "2010-08-31", 127, -23),
    ("bull", "2010-08-31", "2011-02-17", 170, 54),
    ("bear", "2011-02-17", "2011-08-19", 183, -31),
    ("bull", "2011-08-19", "2012-03-26", 220, 35),
    ("bear", "2012-03-26", "2012-07-17", 113, -20),
    ("bull", "2012-07-17", "2015-06-01", 1049, 112),
    ("bear", "2015-06-01", "2016-02-11", 255, -25),
    ("bull", "2016-02-11", "2018-03-12", 760, 159),
    ("bear", "2018-03-12", "2018-12-24", 287, -26),
    ("bull", "2018-12-24", "2020-02-19", 422, 85),
    ("bear", "2020-02-19", "2020-03-18", 28, -35),
    ("bull", "2020-03-18", "2021-12-27", 649, 214),
    ("bear", "2021-12-27", "2022-10-14", 291, -46),
    ("bull", "2022-10-14", "2024-07-10", 635, 173),
    ("bear", "2024-07-10", "2025-04-08", 272, -40),
    ("bull", "2025-04-08", "2025-10-20", 195, 93),
]


def series(*closes: float, start: date = date(2026, 1, 1), step: int = 1) -> list[PricePoint]:
    return [PricePoint(start + timedelta(days=i * step), c) for i, c in enumerate(closes)]


class DetectCyclesTests(unittest.TestCase):
    def test_sox_sample_closes_bull_and_opens_bear(self):
        points = [
            PricePoint(date(2025, 4, 8), 3562.94218291255),
            PricePoint(date(2026, 6, 22), 14634.72240616581),
            PricePoint(date(2026, 7, 17), 11673.88857801999),
            PricePoint(date(2026, 7, 20), 11743.84912277605),
        ]

        cycles = detect_cycles(points, threshold=0.20, seed_kind="bull")

        self.assertEqual(len(cycles), 2)
        bull, bear = cycles
        self.assertEqual((bull.kind, bull.status), ("bull", "completed"))
        self.assertEqual(bull.end_date, date(2026, 6, 22))
        self.assertEqual(bull.duration_days, 440)
        self.assertAlmostEqual(bull.return_pct, 310.7482427402895)
        self.assertEqual(bull.confirmed_date, date(2026, 7, 17))

        self.assertEqual((bear.kind, bear.status), ("bear", "ongoing"))
        self.assertEqual(bear.start_date, date(2026, 6, 22))
        self.assertEqual(bear.end_date, date(2026, 7, 17))
        self.assertEqual(bear.duration_days, 25)
        self.assertAlmostEqual(bear.return_pct, -20.231568088359364)

    def test_ongoing_cycle_uses_extreme_date_instead_of_last_date(self):
        points = [
            PricePoint(date(2026, 1, 1), 100.0),
            PricePoint(date(2026, 1, 2), 75.0),
            PricePoint(date(2026, 1, 3), 80.0),
        ]

        cycle = detect_cycles(points, seed_kind="bear")[0]

        self.assertEqual(cycle.end_date, date(2026, 1, 2))
        self.assertEqual(cycle.return_pct, -25.0)
        self.assertEqual(cycle.status, "ongoing")

    def test_auto_mode_backdates_first_confirmed_bull_to_low(self):
        points = [
            PricePoint(date(2026, 1, 1), 105.0),
            PricePoint(date(2026, 1, 2), 100.0),
            PricePoint(date(2026, 1, 3), 121.0),
        ]

        cycle = detect_cycles(points, seed_kind="auto")[0]

        self.assertEqual(cycle.kind, "bull")
        self.assertEqual(cycle.start_date, date(2026, 1, 2))
        self.assertEqual(cycle.confirmed_date, date(2026, 1, 3))

    def test_bear_closes_and_opens_bull_after_threshold_rebound(self):
        points = [
            PricePoint(date(2026, 1, 1), 100.0),
            PricePoint(date(2026, 1, 2), 70.0),
            PricePoint(date(2026, 1, 3), 84.0),
        ]

        cycles = detect_cycles(points, seed_kind="bear")

        self.assertEqual(len(cycles), 2)
        bear, bull = cycles
        self.assertEqual((bear.kind, bear.status), ("bear", "completed"))
        self.assertEqual(bear.end_date, date(2026, 1, 2))
        self.assertEqual(bear.confirmed_date, date(2026, 1, 3))
        self.assertEqual((bull.kind, bull.status), ("bull", "ongoing"))
        self.assertEqual(bull.start_date, date(2026, 1, 2))
        self.assertAlmostEqual(bull.return_pct, 20.0)


class FailedRallyVoidTests(unittest.TestCase):
    def test_bull_undercutting_its_trough_is_voided_and_bear_resumes(self):
        # Bear 100 -> 60, rally +21.7% to 73, then 59 undercuts 60 while only
        # 19.2% off the rally peak (no 20% bear confirmation needed).
        result = detect(series(100, 60, 73, 59), seed_kind="bear")

        self.assertEqual(len(result.cycles), 1)
        bear = result.cycles[0]
        self.assertEqual((bear.kind, bear.status), ("bear", "ongoing"))
        self.assertEqual((bear.start_close, bear.end_close), (100, 59))
        self.assertEqual(len(result.voided), 1)
        rally = result.voided[0]
        self.assertEqual((rally.start_close, rally.peak_close), (60, 73))
        self.assertEqual(rally.void_date, date(2026, 1, 4))

    def test_rally_voided_after_new_bear_was_confirmed(self):
        # 75 -> 59 confirms a bear from 75 (-21.3%) and undercuts 60 on the
        # same close; the next leg lower must not leave a 60 -> 75 bull behind.
        result = detect(series(100, 60, 75, 61, 59, 55), seed_kind="bear")

        self.assertEqual([c.kind for c in result.cycles], ["bear"])
        self.assertEqual(result.cycles[0].end_close, 55)
        self.assertEqual(result.cycles[0].start_close, 100)
        self.assertEqual(len(result.voided), 1)

    def test_rally_voided_when_undercut_comes_after_bear_confirmation(self):
        result = detect(series(100, 60, 75, 60, 59), seed_kind="bear")

        self.assertEqual([c.kind for c in result.cycles], ["bear"])
        self.assertEqual(result.voided[0].void_date, date(2026, 1, 5))

    def test_nested_failed_rallies_cascade_void_on_same_day(self):
        # Bear 100 -> 60, Rally1 60 -> 80, Bear2 80 -> 62 (>60), Rally2 62 -> 75,
        # then a single close at 58 undercuts both 62 and 60 on 2026-01-06.
        result = detect(series(100, 60, 80, 62, 75, 58), seed_kind="bear")

        self.assertEqual([c.kind for c in result.cycles], ["bear"])
        self.assertEqual((result.cycles[0].start_close, result.cycles[0].end_close), (100, 58))
        self.assertEqual(len(result.voided), 2)
        self.assertEqual(
            [(r.start_close, r.peak_close, r.void_date) for r in result.voided],
            [(60, 80, date(2026, 1, 6)), (62, 75, date(2026, 1, 6))],
        )

    def test_rally_lasting_past_guard_is_protected(self):
        # Peak reached 200 days after the trough: a real (if weak) bull, so the
        # undercut at 59 (only 19.2% off the peak) leaves it running.
        result = detect(series(100, 60, 73, 59, step=200), seed_kind="bear")

        self.assertEqual([c.kind for c in result.cycles], ["bear", "bull"])
        self.assertEqual(result.cycles[-1].status, "ongoing")
        self.assertEqual(result.current.stage, "confirmed")
        self.assertEqual(result.voided, [])

    def test_rally_beating_prior_bear_peak_is_protected(self):
        result = detect(series(100, 60, 105, 59), seed_kind="bear")

        self.assertEqual([c.kind for c in result.cycles], ["bear", "bull", "bear"])
        self.assertEqual(result.voided, [])

    def test_bears_are_never_voided(self):
        # A bear that bounces above its starting peak just completes normally.
        result = detect(series(50, 100, 79, 101), seed_kind="bull")

        self.assertEqual([c.kind for c in result.cycles], ["bull", "bear", "bull"])
        self.assertEqual(result.voided, [])

    def test_guard_zero_keeps_plain_twenty_percent_rule(self):
        result = detect(series(100, 60, 73, 59), seed_kind="bear", guard_days=0)

        self.assertEqual([c.kind for c in result.cycles], ["bear", "bull"])
        self.assertEqual(result.current.stage, "confirmed")
        self.assertEqual(result.voided, [])

    def test_pending_bull_reports_void_settle_and_bear_lines(self):
        result = detect(series(100, 60, 73, 70), seed_kind="bear")

        current = result.current
        self.assertEqual((current.kind, current.stage), ("bull", "pending"))
        self.assertEqual(current.void_line, 60)
        self.assertEqual(current.settle_line, 100)
        self.assertEqual(current.settle_date, date(2026, 1, 2) + timedelta(days=180))
        self.assertAlmostEqual(current.reverse_line, 73 * 0.8)
        self.assertEqual(current.latest.close, 70)
        md = render_markdown(result)
        self.assertIn("| 反弹 |", md)
        self.assertIn("进行中（牛市待确认）", md)
        self.assertIn("反弹（牛市待确认）", md)
        self.assertIn("作废线 60.00", md)
        self.assertIn("转牛线 100.00", md)
        self.assertIn("转牛观察日", md)

    def test_bull_above_prior_peak_is_confirmed(self):
        current = detect(series(100, 60, 110, 105), seed_kind="bear").current

        self.assertEqual((current.kind, current.stage), ("bull", "confirmed"))
        self.assertIsNone(current.void_line)

    def test_to_dict_includes_detection_params(self):
        payload = detect(series(100, 60, 75), threshold=0.25, seed_kind="bear", guard_days=120).to_dict()

        self.assertEqual(payload["params"], {"threshold": 0.25, "guard_days": 120})


class SoxReferenceRegressionTests(unittest.TestCase):
    def test_matches_wind_reference_table_row_by_row(self):
        points = load_prices(FIXTURES / "sox_close_2000_2025.csv")

        result = detect(points, threshold=0.20, seed_kind="auto", guard_days=180)

        # The first leg is the seed bull from the first January 2000 low.
        got = [
            (c.kind, c.start_date.isoformat(), c.end_date.isoformat(),
             c.duration_days, round(c.return_pct))
            for c in result.cycles[1:]
        ]
        self.assertEqual(got, SOX_REFERENCE)
        self.assertEqual(len(result.voided), 14)
        completed = [c for c in result.cycles[1:] if c.status == "completed"]
        bulls = [c for c in completed if c.kind == "bull"]
        bears = [c for c in completed if c.kind == "bear"]
        self.assertEqual(round(sum(c.duration_days for c in bulls) / len(bulls)), 474)
        self.assertEqual(round(sum(c.return_pct for c in bulls) / len(bulls)), 105)
        self.assertEqual(round(sum(c.duration_days for c in bears) / len(bears)), 268)
        self.assertEqual(round(sum(c.return_pct for c in bears) / len(bears)), -38)

    def test_rally_history_agrees_with_a_day_by_day_replay(self):
        points = load_prices(FIXTURES / "sox_close_2000_2025.csv")
        # The file ends in a rally that had already become a bull, so every case has an outcome.
        history = rally_history(detect(points).to_dict())
        # Independent count: a rally upgraded if some day's own reading called it a confirmed bull.
        pending, confirmed = set(), set()
        for end in range(2, len(points) + 1, 5):
            current = detect(points[:end]).current
            if current and current.kind == "bull":
                (pending if current.stage == "pending" else confirmed).add(current.start.date.isoformat())

        outcome = {c["start_date"]: c["outcome"] for c in history["cases"]}
        self.assertEqual(history["total"], len(outcome))
        self.assertEqual(history["total"], history["upgraded"] + history["voided"] + history["reversed"])
        self.assertEqual(history["voided"], 14)
        self.assertEqual({d for d, o in outcome.items() if o == "upgraded"}, confirmed & set(outcome))
        self.assertLessEqual(pending, set(outcome))

    def test_any_guard_between_169_and_361_days_gives_same_table(self):
        points = load_prices(FIXTURES / "sox_close_2000_2025.csv")
        baseline = detect(points, guard_days=180).cycles

        for guard in (169, 270, 361):
            self.assertEqual(detect(points, guard_days=guard).cycles, baseline, guard)
        self.assertNotEqual(detect(points, guard_days=120).cycles, baseline)
        self.assertNotEqual(detect(points, guard_days=362).cycles, baseline)


class RallyHistoryTests(unittest.TestCase):
    CYCLES = [
        {"kind": "bear", "status": "completed", "start_date": "2000-01-01", "start_close": 100.0, "confirmed_date": "2000-08-01"},
        {"kind": "bull", "status": "completed", "start_date": "2000-07-01", "end_date": "2000-09-01",
         "end_close": 90.0, "duration_days": 62, "return_pct": 50.0},
        {"kind": "bear", "status": "completed", "start_date": "2000-09-01", "start_close": 90.0, "confirmed_date": "2001-02-01"},
    ]

    def data(self, voided: int, stage: str = "pending") -> dict:
        rally = {"start_date": "1999-01-01", "confirmed_date": "1999-02-01", "peak_date": "1999-03-01",
                 "return_pct": 25.0, "void_date": "1999-04-01"}
        running = {"kind": "bull", "status": "ongoing", "start_date": "2001-01-01", "end_date": "2001-03-01",
                   "end_close": 80.0, "duration_days": 59, "return_pct": 30.0}
        return {"params": {"threshold": 0.2, "guard_days": 180}, "voided_rallies": [rally] * voided,
                "cycles": [*self.CYCLES, running], "current": {"kind": "bull", "stage": stage, "latest_date": "2001-03-05"}}

    def test_running_rally_is_left_out_and_unconfirmed_reversal_is_not_an_upgrade(self):
        history = rally_history(self.data(voided=9))
        self.assertEqual((history["total"], history["upgraded"], history["voided"], history["reversed"]), (10, 0, 9, 1))
        self.assertEqual(rally_history_text(history),
                         "历史同类情形共 10 次，其中 0 次后来升级为牛市，9 次作废，1 次未确认升级就转入新熊市。")

    def test_too_few_cases_show_no_numbers(self):
        history = rally_history(self.data(voided=8))
        self.assertFalse(history["sufficient"])
        self.assertEqual(rally_history_text(history), "历史同类情形：样本不足。")
        self.assertEqual(rally_history_text(None), "历史同类情形：样本不足。")

    def test_no_history_without_the_voiding_rule_or_cycles(self):
        data = self.data(voided=9)
        self.assertIsNone(rally_history({**data, "params": {"guard_days": 0}}))
        self.assertIsNone(rally_history({**data, "cycles": []}))


class LoadPricesTests(unittest.TestCase):
    def test_loads_case_insensitive_columns_and_honors_as_of(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "prices.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["Date", "Close"])
                writer.writerow(["2026/01/02", "1,234.5"])
                writer.writerow(["2026/01/03", "1,250.0"])
                writer.writerow(["2026/01/04", "1,260.0"])

            points = load_prices(path, as_of=date(2026, 1, 3))

        self.assertEqual(
            points,
            [
                PricePoint(date(2026, 1, 2), 1234.5),
                PricePoint(date(2026, 1, 3), 1250.0),
            ],
        )


if __name__ == "__main__":
    unittest.main()

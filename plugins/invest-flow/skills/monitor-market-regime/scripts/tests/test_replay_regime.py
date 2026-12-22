import sys
import unittest
from datetime import date
from pathlib import Path

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import replay_regime as rr  # noqa: E402


def _build_weekly_fixture(weeks: list[tuple[str, float, float, int, int]]) -> tuple[pd.Series, pd.DataFrame]:
    """Build daily index & breadth series from (friday, close, ratio, nh, nl)."""
    idx_rows: dict[pd.Timestamp, float] = {}
    bd_rows = []
    for fri_str, close, ratio, nh, nl in weeks:
        fri = pd.Timestamp(fri_str)
        for day in pd.bdate_range(end=fri, periods=5):
            idx_rows[day] = close
            bd_rows.append({
                "date": day,
                "nh": nh,
                "nl": nl,
                "daily_nhnl": nh - nl,
                "weekly_nhnl": (nh - nl) * 5,
                "weekly_ratio": ratio,
                "n_eligible": 30,
                "index_close": close,
            })
    index_series = pd.Series(idx_rows).sort_index()
    breadth = pd.DataFrame(bd_rows).set_index("date").sort_index()
    return index_series, breadth


class ReplayRegimeTests(unittest.TestCase):
    def test_synthetic_replay_counts_events_and_filters(self) -> None:
        # Build a sequence: bull -> peak -> bear (with residual P5 then P1) -> pending (continuing P1, non-P1, reappeared P1 -> void)
        weeks = []
        base_dates = pd.date_range("2025-01-03", periods=40, freq="W-FRI")
        for i, dt in enumerate(base_dates):
            d = dt.strftime("%Y-%m-%d")
            if i < 12:
                # Rising bull (80 -> 120) with healthy P5
                close = 80.0 + i * 3.5
                ratio, nh, nl = 0.5, 5, 0
            elif i < 15:
                # Still bull (120 -> 124), breadth turns PX (dried highs, zero lows) for 3 weeks -> 内部转弱
                close = 120.0 + (i - 11) * 1.0
                ratio, nh, nl = 0.0, 0, 0
            elif i < 20:
                # Bear drop (124 -> 80)
                # First 2 bear weeks still have residual P5 from week 11? Actually week 11 was 4+ weeks earlier.
                close = 100.0 if i == 15 else (90.0 if i < 18 else 80.0)
                ratio, nh, nl = (0.1, 1, 1) if i < 18 else (-0.8, 0, 10)
            elif i < 22:
                # Pending rally starts at 80 -> 100 (+25%, below prior peak 123); P1 continues initially
                close = 100.0
                ratio, nh, nl = -0.7, 0, 8
            elif i < 25:
                # Pending rally moves to non-P1 (P2/P5)
                close = 104.0
                ratio, nh, nl = 0.4, 4, 0
            elif i < 27:
                # Reappeared P1 during pending!
                close = 102.0
                ratio, nh, nl = -0.8, 0, 10
            else:
                # Breaks below 80 -> voids rally, resumes bear
                close = 72.0
                ratio, nh, nl = -0.2, 0, 3
            weeks.append((d, close, ratio, nh, nl))

        idx_s, bd = _build_weekly_fixture(weeks)
        result = rr.replay_index(
            "SOX", idx_s, bd,
            start=date(2025, 3, 1),
            as_of=date(2025, 10, 3),
        )
        self.assertGreater(result["weeks_replayed"], 20)
        self.assertEqual(result["observations"]["p3_p4_status"], "未验证")
        # Pending rally that reappeared P1 must be tracked as voided.
        reap = result["observations"]["pending_p1_reappeared"]
        self.assertGreaterEqual(reap["voided"], 1)
        # Render markdown checks key sections and limitation note.
        md = rr.render_markdown([result])
        self.assertIn("幸存者偏差", md)
        self.assertIn("独立事件数", md)
        self.assertIn("未验证", md)
        self.assertIn("待确认期再现 P1", md)
        self.assertEqual(rr.PROMPT_CATEGORIES, rr.br.PROMPT_CATEGORIES)

    def test_excludes_pending_bear_trough_and_pre_settlement_peak_warning(self) -> None:
        base_dates = pd.date_range("2025-01-03", periods=30, freq="W-FRI")
        weeks = []
        for i, dt in enumerate(base_dates):
            d = dt.strftime("%Y-%m-%d")
            if i < 6:
                close, ratio, nh, nl = 100.0 - i * 4.0, 0.0, 0, 0  # bear 100 -> 80
            elif i < 12:
                # Pending rally from 80 -> 96 (still below 100 peak) with PX warning before peak
                close, ratio, nh, nl = 96.0, 0.0, 0, 0
            elif i < 20:
                # Breaks above 100 -> settles into confirmed bull -> peaks at 120
                close, ratio, nh, nl = 105.0 + (i - 12) * 2.0, 0.5, 5, 0
            elif i < 26:
                # Bear drop 119 -> 84
                close, ratio, nh, nl = 119.0 - (i - 19) * 5.8, -0.1, 0, 3
            else:
                # Ongoing pending rally from 84 -> 102 (+21%, below 119 peak)
                close, ratio, nh, nl = 102.0, 0.1, 2, 1
            weeks.append((d, close, ratio, nh, nl))
        idx_s, bd = _build_weekly_fixture(weeks)
        result = rr.replay_index("SOX", idx_s, bd, start=date(2025, 2, 1), as_of=base_dates[-1].date())
        # Bear trough right before ongoing pending rally (2025-06-27) is excluded.
        trough_dates = [t["trough_date"] for t in result["observations"]["bear_troughs"]]
        self.assertNotIn(base_dates[25].strftime("%Y-%m-%d"), trough_dates)
        # Pre-settlement PX weeks during pending rally must not count as warned_before_peak.
        for bp in result["observations"]["bull_peaks"]:
            self.assertFalse(bp["warned_before_peak"])


if __name__ == "__main__":
    unittest.main()

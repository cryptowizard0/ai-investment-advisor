"""Cross-skill check: cycle and valuation agree on the same P/E percentile.

monitor-index-cycle's "估值：" takeaway and monitor-index-valuation's
sensitivity table must report the same percentile for the same series, date
and window (issue #36). Both go through market-data-router's
index_valuation.windowed_percentile; this test pins that they keep doing so.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SKILLS = SCRIPTS.parents[1]
sys.path.insert(0, str(SCRIPTS))

from render_cycle_html import pe_takeaway  # noqa: E402


def load_valuation_module():
    path = SKILLS / "monitor-index-valuation" / "scripts" / "generate_report.py"
    spec = importlib.util.spec_from_file_location("valuation_generate_report", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class AlignmentTests(unittest.TestCase):
    def test_takeaway_matches_valuation_ten_year_column(self) -> None:
        valuation = load_valuation_module()
        iv = valuation.iv
        start = date(2012, 8, 10)
        # 14 years of weekly P/E with a cycle in it; last reading mid-range.
        values = [20 + 10 * ((i % 260) / 260) for i in range(14 * 52)] + [23.4]
        dates = [start + timedelta(weeks=i) for i in range(len(values))]
        series = iv.Series(dates, values)

        columns = valuation.series_columns(series, dates[-1], [10.0])
        valuation_pct = columns[0].lookup(values[-1])

        head, _ = pe_takeaway(list(zip(dates, values)), dates[-1].isoformat(), None,
                              percentile_years=10)
        cycle_pct = float(re.search(r"处于 (\d+)% 分位", head).group(1))

        self.assertEqual(columns[0].label, "10 年")
        self.assertIn("10 年中位数", head)
        self.assertEqual(round(valuation_pct), cycle_pct)
        self.assertAlmostEqual(
            valuation_pct,
            iv.windowed_percentile(values[-1], series, dates[-1], 10).percentile,
        )


if __name__ == "__main__":
    unittest.main()

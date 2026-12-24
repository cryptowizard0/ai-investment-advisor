import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build_nhnl as bn  # noqa: E402


def daily_index(periods: int, start: str = "2024-01-01") -> pd.DatetimeIndex:
    return pd.bdate_range(start, periods=periods)


def synthetic_prices(periods: int = 320) -> pd.DataFrame:
    idx = daily_index(periods)
    up = pd.Series(range(1, periods + 1), index=idx, dtype=float)
    down = pd.Series(range(periods, 0, -1), index=idx, dtype=float)
    flat = pd.Series(100.0, index=idx)
    short = flat.copy()
    short.iloc[:-100] = float("nan")  # listed too recently to be eligible
    return pd.DataFrame({"UP": up, "DOWN": down, "FLAT": flat, "SHORT": short})


def breadth_frame(weekly_targets: list[float], nh_per_day: list[int],
                  nl_per_day: list[int]) -> pd.DataFrame:
    idx = daily_index(len(weekly_targets) * 5, start="2024-01-01")
    ratio = [weekly_targets[i // 5] for i in range(len(idx))]
    nh = [nh_per_day[i // 5] for i in range(len(idx))]
    nl = [nl_per_day[i // 5] for i in range(len(idx))]
    return pd.DataFrame({"weekly_ratio": ratio, "nh": nh, "nl": nl,
                         "daily_nhnl": [h - l for h, l in zip(nh, nl)]}, index=idx)


class ThresholdTests(unittest.TestCase):
    def test_absolute_equivalents_scale_with_universe(self) -> None:
        thresholds = bn.abs_thresholds(30)
        self.assertAlmostEqual(thresholds["capitulation"], -17.13, places=2)
        self.assertAlmostEqual(thresholds["bull_confirm"], 10.71, places=2)


class BreadthTests(unittest.TestCase):
    def test_counts_and_eligibility(self) -> None:
        breadth = bn.compute_breadth(synthetic_prices(), lookback=252)
        last = breadth.iloc[-1]
        self.assertEqual(last["nh"], 1)       # UP keeps making 252d highs
        self.assertEqual(last["nl"], 1)       # DOWN keeps making 252d lows
        self.assertEqual(last["daily_nhnl"], 0)
        self.assertEqual(last["n_eligible"], 3)  # SHORT lacks 252d of history
        self.assertAlmostEqual(last["weekly_ratio"], 0.0)

    def test_warmup_rows_are_nan(self) -> None:
        breadth = bn.compute_breadth(synthetic_prices(), lookback=252)
        self.assertTrue(pd.isna(breadth["weekly_ratio"].iloc[100]))


class IndicatorTests(unittest.TestCase):
    def test_impulse_colors_track_trend(self) -> None:
        idx = daily_index(80)
        rising = pd.Series([100 * 1.01 ** i for i in range(80)], index=idx)
        falling = pd.Series([100 * 0.99 ** i for i in range(80)], index=idx)
        self.assertEqual(bn.impulse(rising).iloc[-1], "green")
        self.assertEqual(bn.impulse(falling).iloc[-1], "red")

    def test_below_level_episodes_finds_troughs(self) -> None:
        idx = pd.date_range("2024-01-05", periods=7, freq="W-FRI")
        series = pd.Series([0.1, -0.2, -0.5, -0.1, 0.2, -0.3, 0.4], index=idx)
        episodes = bn.below_level_episodes(series, 0.0)
        self.assertEqual(len(episodes), 2)
        self.assertAlmostEqual(episodes[0]["trough"], -0.5)
        self.assertAlmostEqual(episodes[1]["trough"], -0.3)
        self.assertIsNotNone(episodes[1]["end"])


class DivergenceTests(unittest.TestCase):
    def build(self, second_trough: float):
        idx = pd.date_range("2024-01-05", periods=12, freq="W-FRI")
        ratio = pd.Series([0.2, -0.5, -2.0, -0.4, 0.3, 0.1,
                           -0.3, second_trough, -0.2, 0.4, 0.5, 0.6], index=idx)
        price = pd.Series([110, 105, 100, 102, 108, 107,
                           95, 90, 96, 104, 108, 112], index=idx, dtype=float)
        return ratio, price

    def test_valid_divergence_detected(self) -> None:
        found = bn.divergence_check(*self.build(second_trough=-0.9))
        self.assertIsNotNone(found)
        self.assertAlmostEqual(found["first"]["trough"], -2.0)
        self.assertAlmostEqual(found["second"]["trough"], -0.9)

    def test_shallow_requirement_enforced(self) -> None:
        self.assertIsNone(bn.divergence_check(*self.build(second_trough=-1.5)))


class FalseBreakoutTests(unittest.TestCase):
    def test_break_and_reclaim_detected(self) -> None:
        idx = daily_index(250)
        close = pd.Series(100.0, index=idx)
        close.iloc[150] = 90.0   # prior significant low
        close.iloc[210] = 89.0   # break below it...
        close.iloc[211:214] = 92.0  # ...reclaimed within days
        events = bn.false_breakouts(close)
        self.assertEqual(len(events), 1)
        self.assertAlmostEqual(events[0]["ref_low"], 90.0)


class ClassifyTests(unittest.TestCase):
    def test_capitulation_is_p1(self) -> None:
        frame = breadth_frame([0.0] * 11 + [-1.0], [0] * 12, [20] * 12)
        self.assertEqual(bn.classify(frame, None)["state"], "P1")

    def test_recent_confirm_is_p5(self) -> None:
        frame = breadth_frame([0.0] * 11 + [0.5], [10] * 12, [0] * 12)
        self.assertEqual(bn.classify(frame, None)["state"], "P5")

    def test_dried_highs_without_lows_is_judgment_zone(self) -> None:
        targets = [0.5] * 24 + [0.0] * 6
        nh = [8] * 24 + [0] * 6
        frame = breadth_frame(targets, nh, [0] * 30)
        self.assertEqual(bn.classify(frame, None)["state"], "PX")

    def test_dried_highs_with_lows_is_p0(self) -> None:
        targets = [0.5] * 24 + [0.0] * 3 + [-0.1] * 3
        nh = [8] * 24 + [0] * 6
        nl = [0] * 24 + [0] * 3 + [2] * 3
        frame = breadth_frame(targets, nh, nl)
        self.assertEqual(bn.classify(frame, None)["state"], "P0")

    def test_prior_bull_confirmation_with_intact_breadth_is_p6(self) -> None:
        targets = [0.1] * 8 + [0.5] + [0.1] * 12
        frame = breadth_frame(targets, [2] * 21, [1] * 21)
        verdict = bn.classify(frame, None)
        self.assertEqual(verdict["state"], "P6")
        self.assertIn("宽度牛市确认", verdict["reasons"][0])

    def test_non_extreme_breadth_is_neutral(self) -> None:
        frame = breadth_frame([0.1] * 12, [2] * 12, [1] * 12)
        self.assertEqual(bn.classify(frame, None)["state"], "NEUTRAL")

    def test_less_than_eight_weeks_is_neutral_with_reason(self) -> None:
        frame = breadth_frame([0.1] * 7, [2] * 7, [1] * 7)
        result = bn.classify(frame, None)
        self.assertEqual(result["state"], "NEUTRAL")
        self.assertIn("样本不足", result["reasons"][0])


class CliTests(unittest.TestCase):
    def test_offline_json_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            prices = synthetic_prices()[["UP", "DOWN", "FLAT"]]
            prices.to_csv(tmp_path / "prices.csv")
            index_close = prices["FLAT"].rename("close")
            index_close.to_csv(tmp_path / "index.csv")
            (tmp_path / "tickers.txt").write_text("UP\nDOWN\nFLAT\n", encoding="utf-8")
            output = bn.run([
                "--tickers-file", str(tmp_path / "tickers.txt"),
                "--prices-file", str(tmp_path / "prices.csv"),
                "--index-file", str(tmp_path / "index.csv"),
                "--label", "test", "--format", "json",
                "--cache-dir", str(tmp_path / "cache"),
            ])
            result = json.loads(output)
            self.assertEqual(result["label"], "TEST")
            self.assertEqual(result["n_universe"], 3)
            self.assertIn(result["state"], bn.STATE_LABELS)
            self.assertIn("宽度", result["state_label"])
            self.assertEqual(len(result["recent_weeks"]), 8)
            self.assertTrue((tmp_path / "cache" / "nhnl_daily_TEST.csv").exists())

    def test_registered_indices_are_available_as_presets(self) -> None:
        self.assertEqual({p["label"] for p in bn.PRESETS.values()},
                         {"SOX", "NDX", "SPX", "DJI", "000688", "399006", "000300",
                          "HSTECH", "HSI", "N225"})

    def test_ndx_preset_loaded_with_constituents(self) -> None:
        preset = bn.PRESETS["ndx"]
        self.assertEqual(preset["index"], "^NDX")
        self.assertEqual(preset["label"], "NDX")
        self.assertGreaterEqual(len(preset["tickers"]), 100)
        self.assertIn("NVDA", preset["tickers"])
        self.assertIn("AAPL", preset["tickers"])
        self.assertEqual(len(preset["tickers"]), len(set(preset["tickers"])))


class CachedPresetTests(unittest.TestCase):
    """--preset reads the shared pool; no test here touches the network."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patcher = mock.patch.dict(os.environ, {"INVESTFLOW_CACHE_DIR": str(self.root)})
        patcher.start()
        self.addCleanup(patcher.stop)

        self.members = bn.PRESETS["sox"]["tickers"]
        idx = pd.bdate_range(end="2026-12-22", periods=320)
        self.prices = pd.DataFrame(
            {s: [100 + (day * (n + 3)) % 37 for day in range(320)]
             for n, s in enumerate(self.members)}, index=idx, dtype=float)
        self.store(self.prices)
        self.index_file = self.root / "index-cycle" / "SOX-close.csv"
        self.index_file.parent.mkdir()
        self.index_close = self.prices.mean(axis=1).rename("close")
        self.index_close.to_csv(self.index_file, index_label="date")

    def store(self, prices: pd.DataFrame) -> None:
        bn.daily_bars.refresh(
            list(prices), self.root, now=datetime(2026, 12, 24, 12, tzinfo=timezone.utc),
            download=lambda wanted, start: {
                s: pd.DataFrame({"close": prices[s], "volume": 1.0}) for s in wanted})

    def run_json(self, *extra: str) -> dict:
        return json.loads(bn.run(["--preset", "sox", "--format", "json", *extra]))

    def test_cache_and_offline_modes_give_the_same_result(self) -> None:
        self.prices.to_csv(self.root / "wide.csv")
        cached = self.run_json()
        self.assertEqual(cached.pop("data_notes"), [])
        self.assertEqual(cached, self.run_json("--prices-file", str(self.root / "wide.csv"),
                                               "--index-file", str(self.index_file)))

    def test_index_close_alone_does_not_advance_the_cutoff(self) -> None:
        day = pd.Timestamp("2026-12-23")
        prices = self.prices.copy()
        prices.loc[day] = float("nan")
        prices.loc[day, self.members[0]] = 101.0
        self.store(prices)
        self.index_close.loc[day] = 120.0
        self.index_close.to_csv(self.index_file, index_label="date")
        result = self.run_json()
        self.assertEqual(result["asof"], "2026-12-22")
        self.assertEqual(result["n_eligible"], len(self.members))
        self.assertTrue(any("覆盖率不足" in note for note in result["data_notes"]))
        self.assertAlmostEqual(result["index"]["close"], self.index_close.loc["2026-12-22"])
        self.assertTrue(any("2026-12-23" in note and "截断" in note
                            for note in result["data_notes"]))

    def test_index_prices_after_the_cutoff_change_nothing(self) -> None:
        expected = self.run_json()
        for day in pd.bdate_range("2026-12-23", periods=3):
            self.index_close.loc[day] = self.index_close.iloc[-1] * 2
        self.index_close.to_csv(self.index_file, index_label="date")
        result = self.run_json()
        self.assertEqual(result["index"], expected["index"])
        self.assertEqual(result["state"], expected["state"])

    def test_stray_date_of_one_member_is_removed(self) -> None:
        expected = self.run_json()
        prices = self.prices.copy()
        prices.loc[pd.Timestamp("2026-11-21")] = float("nan")  # a Saturday
        prices.loc[pd.Timestamp("2026-11-21"), self.members[0]] = 101.0
        self.store(prices.sort_index())
        result = self.run_json()
        self.assertEqual(result["n_eligible"], expected["n_eligible"])
        self.assertEqual(result["state"], expected["state"])
        self.assertTrue(any("2026-11-21" in note for note in result["data_notes"]))

    def test_members_lost_to_gaps_are_reported(self) -> None:
        prices = self.prices.copy()
        prices.iloc[-20, :12] = float("nan")
        self.store(prices)
        result = self.run_json()
        self.assertEqual(result["n_eligible"], len(self.members) - 12)
        note = next(n for n in result["data_notes"] if "中间缺数据" in n)
        self.assertIn("12 只", note)
        self.assertIn(self.members[0], note)

    def test_past_gaps_that_shrank_the_sample_are_reported(self) -> None:
        prices = self.prices.copy()
        prices.iloc[10, :12] = float("nan")  # out of the final window again
        self.store(prices)
        result = self.run_json()
        self.assertEqual(result["n_eligible"], len(self.members))
        self.assertTrue(any("历史" in n and "12 只" in n for n in result["data_notes"]))

    def test_empty_pool_and_missing_index_close_fail_loudly(self) -> None:
        self.index_file.unlink()
        with self.assertRaisesRegex(SystemExit, "缺少指数收盘.*index_closes.py fetch --code SOX"):
            self.run_json()
        with mock.patch.dict(os.environ, {"INVESTFLOW_CACHE_DIR": str(self.root / "empty")}):
            with self.assertRaisesRegex(SystemExit, "daily_bars.py fetch --code SOX"):
                self.run_json()

    def test_online_preset_takes_the_index_from_its_registered_source(self) -> None:
        members = bn.PRESETS["000688"]["tickers"]
        prices = pd.DataFrame({s: self.prices.iloc[:, n % 30] for n, s in enumerate(members)})
        yahoo = mock.Mock()
        yahoo.download.return_value = pd.concat({"Close": prices}, axis=1)
        source = mock.Mock(return_value=self.index_close)
        with (mock.patch.dict(sys.modules, {"yfinance": yahoo}),
              mock.patch.object(bn.index_closes.time, "sleep"),
              mock.patch.dict(bn.index_closes.PROVIDERS, {"csindex": ("中证指数官网", source)})):
            argv = ["--preset", "000688", "--online", "--format", "json"]
            result = json.loads(bn.run(argv))
            source.side_effect = [ConnectionError("reset"), self.index_close]
            self.assertEqual(json.loads(bn.run(argv)), result)
            source.side_effect = ConnectionError("reset")
            with self.assertRaisesRegex(SystemExit, "没有抓到 000688 的指数收盘.*ConnectionError"):
                bn.run(argv)
            source.side_effect, source.return_value = None, pd.Series(dtype=float)
            with self.assertRaisesRegex(SystemExit, "没有抓到 000688 的指数收盘.*返回为空"):
                bn.run(argv)
        # Members only, and none when the index is unavailable.
        self.assertEqual(yahoo.download.call_count, 2)
        self.assertEqual(source.call_args.args[0], "000688")
        self.assertAlmostEqual(result["index"]["close"], self.index_close.iloc[-1])

    def test_unreadable_list_only_breaks_its_own_preset(self) -> None:
        with mock.patch.object(bn.daily_bars, "constituents",
                               side_effect=lambda e: ["NVDA"] if e["code"] != "SOX"
                               else (_ for _ in ()).throw(FileNotFoundError("sox list"))):
            presets, errors = bn.load_presets()
        self.assertEqual(set(errors), {"sox"})
        self.assertIn("ndx", presets)
        with mock.patch.multiple(bn, PRESETS=presets, PRESET_ERRORS=errors):
            with self.assertRaisesRegex(SystemExit, "sox list"):
                self.run_json()

    def test_bare_cache_dir_writes_to_the_shared_root(self) -> None:
        self.run_json("--cache-dir")
        self.assertTrue((self.root / "nhnl" / "nhnl_daily_SOX.csv").exists())


if __name__ == "__main__":
    unittest.main()

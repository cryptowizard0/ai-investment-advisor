import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cache_paths  # noqa: E402
import daily_bars as db  # noqa: E402

NOW = datetime(2026, 12, 23, 23, 0, tzinfo=timezone.utc)  # every market closed


def bars(end: str = "2026-12-22", periods: int = 60, close: float = 10.0) -> pd.DataFrame:
    index = pd.bdate_range(end=end, periods=periods)
    return pd.DataFrame({"close": close, "volume": 100.0}, index=index)


class PoolTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def refresh(self, data: dict, symbols=None, now: datetime = NOW) -> db.RefreshResult:
        return db.refresh(symbols or list(data), self.root, now=now,
                          download=lambda wanted, start: {
                              s: data[s] for s in wanted if data.get(s) is not None})


class RefreshTests(PoolTestCase):
    def test_overlapping_members_are_downloaded_once(self) -> None:
        asked: list[str] = []

        def download(symbols, start):
            asked.extend(symbols)
            return {s: bars() for s in symbols}

        db.refresh(["NVDA", "AMD", "NVDA", "0700.HK"], self.root, download=download, now=NOW)
        self.assertEqual(sorted(asked), ["0700.HK", "AMD", "NVDA"])

    def test_batches_never_mix_markets(self) -> None:
        batches: list[list[str]] = []

        def download(symbols, start):
            batches.append(symbols)
            return {s: bars() for s in symbols}

        db.refresh(["NVDA", "0700.HK", "300750.SZ"], self.root, download=download, now=NOW)
        self.assertEqual(batches, [["NVDA"], ["0700.HK"], ["300750.SZ"]])

    def test_file_is_replaced_not_spliced(self) -> None:
        self.refresh({"NVDA": bars(end="2026-12-21", close=10)})
        self.refresh({"NVDA": bars(end="2026-12-22", close=5)})  # e.g. after a split
        self.assertEqual(set(db.read_bars("NVDA", self.root)["close"]), {5.0})

    def test_failed_fetch_keeps_old_file_and_marks_stale(self) -> None:
        self.refresh({"NVDA": bars(), "AMD": bars()})
        path = db.bars_path("NVDA", self.root)
        before = path.read_bytes()
        result = self.refresh({"NVDA": None, "AMD": bars()})
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(result.updated, ["AMD"])
        self.assertEqual(result.stale, {"NVDA": "返回为空"})
        self.assertEqual(db.load_status(self.root)["NVDA"]["status"], "stale")
        self.refresh({"NVDA": bars()})
        self.assertEqual(db.load_status(self.root)["NVDA"]["status"], "ok")

    def test_download_error_keeps_every_old_file(self) -> None:
        self.refresh({"NVDA": bars()})

        def broken(symbols, start):
            raise ConnectionError("offline")

        result = db.refresh(["NVDA"], self.root, download=broken, now=NOW)
        self.assertIn("ConnectionError", result.stale["NVDA"])
        self.assertEqual(len(db.read_bars("NVDA", self.root)), 60)

    def test_missing_symbol_is_retried_once(self) -> None:
        calls: list[list[str]] = []

        def flaky(symbols, start):
            calls.append(list(symbols))
            return {s: bars() for s in symbols if s != "AMD" or len(calls) > 1}

        result = db.refresh(["NVDA", "AMD"], self.root, download=flaky, now=NOW)
        self.assertEqual(calls, [["NVDA", "AMD"], ["AMD"]])
        self.assertEqual(result.stale, {})

    def test_shorter_or_older_history_is_rejected(self) -> None:
        old = bars(periods=100)
        self.assertIsNone(db.rejection(old, bars(periods=101)))
        self.assertIn("历史变短", db.rejection(old, bars(periods=60)))
        self.assertIn("倒退", db.rejection(old, bars(end="2026-12-21", periods=100)))
        self.assertIn("历史变短", db.rejection(old, old.drop(old.index[20:40])))

    def test_no_temporary_files_left_behind(self) -> None:
        self.refresh({"NVDA": bars()})
        names = sorted(p.name for p in cache_paths.daily_bars_dir(self.root).iterdir())
        self.assertEqual(names, ["NVDA.csv", "_status.json"])

    def test_second_refresh_on_same_root_is_refused(self) -> None:
        with db.refresh_lock(self.root):
            with self.assertRaises(db.RefreshLocked):
                self.refresh({"NVDA": bars()})
        self.refresh({"NVDA": bars()})  # released afterwards


class CleanBarsTests(unittest.TestCase):
    def last(self, symbol: str, now: str) -> str:
        raw = bars(end="2026-12-22")
        cleaned = db.clean_bars(raw, symbol, datetime.fromisoformat(now))
        return str(cleaned.index[-1].date())

    def test_running_session_is_dropped_per_market(self) -> None:
        self.assertEqual(self.last("NVDA", "2026-12-22T20:59:00+00:00"), "2026-12-21")
        self.assertEqual(self.last("NVDA", "2026-12-22T21:31:00+00:00"), "2026-12-22")
        self.assertEqual(self.last("688002.SS", "2026-12-22T06:59:00+00:00"), "2026-12-21")
        self.assertEqual(self.last("688002.SS", "2026-12-22T07:31:00+00:00"), "2026-12-22")
        self.assertEqual(self.last("0700.HK", "2026-12-22T08:10:00+00:00"), "2026-12-21")
        self.assertEqual(self.last("7203.T", "2026-12-22T06:59:00+00:00"), "2026-12-21")
        self.assertEqual(self.last("7203.T", "2026-12-22T07:01:00+00:00"), "2026-12-22")

    def test_blank_closes_are_not_written(self) -> None:
        raw = bars()
        raw.iloc[-1, 0] = float("nan")
        self.assertEqual(len(db.clean_bars(raw, "NVDA", NOW)), len(raw) - 1)

    def test_unknown_symbols_are_refused(self) -> None:
        for symbol in ("688002.XX", "../NVDA", "nvda", ""):
            with self.assertRaises(ValueError, msg=symbol):
                db.market_of(symbol)


class CutoffTests(PoolTestCase):
    NAMES = [f"T{i}" for i in range(20)]

    def pool(self, **overrides) -> db.PoolCloses:
        data = {name: bars() for name in self.NAMES} | overrides
        self.refresh(data)
        return db.load_closes(self.NAMES, self.root)

    def test_thinly_covered_last_day_does_not_move_cutoff(self) -> None:
        pool = self.pool(T0=bars(end="2026-12-23", periods=61))
        self.assertEqual(str(pool.closes.index[-1].date()), "2026-12-23")
        self.assertEqual(str(db.coverage_cutoff(pool).date()), "2026-12-22")

    def test_threshold_is_inclusive(self) -> None:
        lag = bars().iloc[:-1]
        pool = self.pool(T0=lag, T1=lag)  # 18/20 on the last day
        self.assertEqual(str(db.coverage_cutoff(pool).date()), "2026-12-21")
        self.refresh({"T1": bars()})  # 19/20 = exactly 95%
        pool = db.load_closes(self.NAMES, self.root)
        self.assertEqual(str(db.coverage_cutoff(pool).date()), "2026-12-22")

    def test_suspended_members_do_not_hold_the_cutoff_back(self) -> None:
        pool = self.pool(T0=bars().iloc[:-10])
        self.assertEqual(str(db.coverage_cutoff(pool).date()), "2026-12-22")

    def test_many_lagging_members_are_missing_data_not_suspensions(self) -> None:
        for sessions in (5, 6, 20):
            with self.subTest(sessions=sessions):
                self.setUp()
                late = bars().iloc[:-sessions]
                pool = self.pool(**{name: late for name in self.NAMES[:7]})
                self.assertEqual(db.coverage_cutoff(pool), late.index[-1])

    def test_late_start_still_expects_members_with_failed_fetches(self) -> None:
        self.refresh({name: bars(end="2026-06-30") for name in self.NAMES})
        self.refresh({name: None if name in {"T0", "T1"} else bars(periods=200)
                      for name in self.NAMES})
        pool = db.load_closes(self.NAMES, self.root, start="2026-11-02")
        self.assertIsNone(db.coverage_cutoff(pool))  # 18/20 all along

    def test_failed_fetches_do_hold_the_cutoff_back(self) -> None:
        self.refresh({name: bars(end="2026-12-08") for name in self.NAMES})
        self.refresh({name: None if name in {"T0", "T1"} else bars() for name in self.NAMES})
        pool = db.load_closes(self.NAMES, self.root)
        self.assertEqual(set(pool.stale), {"T0", "T1"})
        self.assertEqual(str(db.coverage_cutoff(pool).date()), "2026-12-08")

    def test_recent_listings_are_not_expected_earlier(self) -> None:
        pool = self.pool(T0=bars(periods=3), T1=bars(periods=3))
        pool.closes = pool.closes.iloc[:-3]
        self.assertEqual(db.coverage_cutoff(pool), pool.closes.index[-1])

    def test_missing_files_count_against_coverage(self) -> None:
        self.refresh({name: bars() for name in self.NAMES[:18]})
        pool = db.load_closes(self.NAMES, self.root)
        self.assertEqual(pool.missing, ["T18", "T19"])
        self.assertEqual(pool.closes.shape[1], 20)
        self.assertIsNone(db.coverage_cutoff(pool))

    def test_untraded_unchanged_tail_is_reported(self) -> None:
        frozen = bars()
        frozen.iloc[-10:, 1] = 0.0
        moving = frozen.copy()  # zero volume on days with real price changes
        moving["close"] = range(1, len(moving) + 1)
        pool = self.pool(T0=frozen, T1=moving)
        self.assertEqual(pool.frozen, {"T0": str(frozen.index[-11].date())})
        self.assertEqual(int(pool.closes["T0"].notna().sum()), 60)  # bars are kept
        earlier = db.load_closes(self.NAMES, self.root, end=str(frozen.index[-11].date()))
        self.assertEqual(earlier.frozen, {})

    def test_one_table_cannot_mix_markets(self) -> None:
        with self.assertRaises(ValueError):
            db.load_closes(["NVDA", "0700.HK"], self.root)


class RegistryTests(unittest.TestCase):
    def test_every_registered_index_has_a_dated_sourced_list(self) -> None:
        entries = db.load_registry()
        self.assertEqual({e["code"] for e in entries},
                         {"SOX", "NDX", "SPX", "DJI", "000688", "399006", "000300",
                          "HSTECH", "HSI", "N225"})
        for entry in entries:
            with self.subTest(code=entry["code"]):
                header = (db.SKILLS_ROOT / entry["constituents_file"]).read_text(encoding="utf-8")
                self.assertRegex(header, r"(?m)^# Effective: .*\d{4}-\d{2}-\d{2}")
                self.assertRegex(header, r"(?m)^# Source: https://")
                members = db.constituents(entry)
                self.assertEqual(len(members), len(set(members)))
                self.assertLessEqual(abs(len(members) - entry["nominal_constituents"]), 3)
                self.assertEqual(len({db.MARKETS[db.market_of(s)][0] for s in members}), 1)

    def test_mainland_hong_kong_and_japan_codes_use_yahoo_form(self) -> None:
        patterns = {
            "000688": r"68\d{4}\.SS",
            "399006": r"30\d{4}\.SZ",
            "000300": r"(?:6[08]\d{4}\.SS|[03]\d{5}\.SZ)",
            "HSTECH": r"\d{4}\.HK",
            "HSI": r"\d{4}\.HK",
            "N225": r"\d{3}[0-9A-Z]\.T",
        }
        for entry in db.load_registry():
            for symbol in db.constituents(entry) if entry["code"] in patterns else []:
                self.assertTrue(re.fullmatch(patterns[entry["code"]], symbol), symbol)


class CachePathTests(unittest.TestCase):
    def test_environment_variable_moves_every_cache(self) -> None:
        with mock.patch.dict(os.environ, {cache_paths.CACHE_DIR_ENV: "/shared/cache"}):
            self.assertEqual(cache_paths.index_close_path("sox"),
                             Path("/shared/cache/index-cycle/SOX-close.csv"))
            self.assertEqual(db.bars_path("NVDA"), Path("/shared/cache/daily-bars/NVDA.csv"))
        with mock.patch.dict(os.environ, {cache_paths.CACHE_DIR_ENV: ""}):
            self.assertEqual(cache_paths.cache_root(), Path("output/cache/market-data"))


class CliTests(PoolTestCase):
    def run_cli(self, *argv: str, download=None) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = db.main([*argv, "--cache-root", str(self.root)])
        return code, out.getvalue()

    def test_fetch_reports_failures_through_exit_code(self) -> None:
        members = db.constituents(next(e for e in db.load_registry() if e["code"] == "SOX"))
        good = {s: bars() for s in members}
        with mock.patch.object(db.refresh, "__kwdefaults__", {
                **db.refresh.__kwdefaults__, "now": NOW,
                "download": lambda wanted, start: {s: good[s] for s in wanted if s in good}}):
            self.assertEqual(self.run_cli("fetch", "--code", "sox")[0], 0)
            del good["NVDA"]
            code, text = self.run_cli("fetch", "--code", "SOX")
        self.assertEqual(code, 1)
        self.assertIn("过期 NVDA", text)
        self.assertEqual(json.loads((cache_paths.daily_bars_dir(self.root) / db.STATUS_NAME)
                                    .read_text(encoding="utf-8"))["NVDA"]["status"], "stale")

    def test_lagging_data_is_an_unhealthy_exit(self) -> None:
        members = db.constituents(next(e for e in db.load_registry() if e["code"] == "SOX"))
        late = {s: bars().iloc[:-6] if n < 10 else bars() for n, s in enumerate(members)}
        db.refresh(members, self.root, now=NOW, download=lambda wanted, start: {
            s: late[s] for s in wanted})
        code, text = self.run_cli("show", "--code", "SOX")
        self.assertEqual(code, 1)
        self.assertIn("覆盖率不足", text)
        self.assertIn(f"滞后 {members[0]}", text)

    def test_unreadable_constituent_list_is_a_clear_error(self) -> None:
        with mock.patch.object(db, "SKILLS_ROOT", self.root):
            with self.assertRaisesRegex(SystemExit, "sox-constituents.txt"):
                self.run_cli("show", "--code", "SOX")

    def test_locked_cache_exits_with_error(self) -> None:
        with db.refresh_lock(self.root):
            code, text = self.run_cli("fetch", "--code", "SOX")
        self.assertEqual(code, 2)
        self.assertIn("another refresh", text)


if __name__ == "__main__":
    unittest.main()

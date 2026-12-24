import contextlib
import io
import json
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
import index_closes as ic  # noqa: E402

NOW = datetime(2026, 12, 23, 23, 0, tzinfo=timezone.utc)  # every market closed
ENTRIES = {entry["code"]: entry for entry in db.load_registry()}


def closes(end: str = "2026-12-22", periods: int = 60, base: float = 100.0) -> pd.Series:
    index = pd.bdate_range(end=end, periods=periods)
    return pd.Series([base + n for n in range(periods)], index=index, dtype=float)


class IndexCloseTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patcher = mock.patch.object(ic.time, "sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)

    def refresh(self, data: dict, now: datetime = NOW, **options) -> ic.RefreshResult:
        return ic.refresh([ENTRIES[c] for c in data], self.root, now=now,
                          fetch=lambda entry: data[entry["code"]], **options)

    def path(self, code: str) -> Path:
        return cache_paths.index_close_path(code, self.root)


class RefreshTests(IndexCloseTestCase):
    def test_file_format_and_recorded_source(self) -> None:
        self.refresh({"000688": closes(periods=2)})
        self.assertEqual(self.path("000688").read_text(encoding="utf-8"),
                         "date,close\n2026-12-21,100.0\n2026-12-22,101.0\n")
        self.assertEqual(ic.load_status(self.root)["000688"], {
            "status": "ok", "source": "中证指数官网", "symbol": "000688",
            "updated_at": "2026-12-23T23:00:00+00:00",
            "first": "2026-12-21", "last": "2026-12-22", "rows": 2})
        self.assertEqual(sorted(p.name for p in self.path("000688").parent.iterdir()),
                         ["000688-close.csv", "_status.json"])

    def test_one_failed_index_keeps_its_file_and_does_not_stop_the_others(self) -> None:
        self.refresh({"SOX": closes(), "NDX": closes()})
        before = self.path("SOX").read_bytes()
        newer = closes(end="2026-12-23", periods=61)
        result = self.refresh({"SOX": pd.Series(dtype=float), "NDX": newer})
        self.assertEqual((result.updated, result.stale), (["NDX"], {"SOX": "返回为空"}))
        self.assertEqual(self.path("SOX").read_bytes(), before)
        status = ic.load_status(self.root)["SOX"]
        self.assertEqual((status["status"], status["last"]), ("stale", "2026-12-22"))
        self.refresh({"SOX": newer})
        self.assertEqual(ic.load_status(self.root)["SOX"]["status"], "ok")

    def test_failed_requests_are_retried_with_growing_pauses(self) -> None:
        fetch = mock.Mock(side_effect=[ConnectionError("reset"), closes().iloc[:0], closes()])
        result = ic.refresh([ENTRIES["HSTECH"]], self.root, fetch=fetch, now=NOW)
        self.assertEqual(result.updated, ["HSTECH"])
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [0, 5, 10])
        fetch = mock.Mock(side_effect=ConnectionError("reset"))
        result = ic.refresh([ENTRIES["HSTECH"]], self.root, fetch=fetch, now=NOW)
        self.assertEqual(fetch.call_count, 1 + len(ic.RETRY_PAUSES))
        self.assertIn("ConnectionError", result.stale["HSTECH"])

    def test_running_session_is_dropped_by_the_index_own_market(self) -> None:
        raw = closes(end="2026-12-23")
        morning = datetime(2026, 12, 23, 4, tzinfo=timezone.utc)  # noon in Shanghai / 13:00 in Tokyo
        tokyo_done = datetime(2026, 12, 23, 7, 1, tzinfo=timezone.utc)  # 16:01 JST, 15:01 HK/SH
        evening = datetime(2026, 12, 23, 10, tzinfo=timezone.utc)  # 05:00 in New York, 18:00 HK
        for code, now, last in (
            ("000688", morning, "2026-12-22"),
            ("000688", evening, "2026-12-23"),
            ("000300", morning, "2026-12-22"),
            ("000300", evening, "2026-12-23"),
            ("N225", morning, "2026-12-22"),
            ("N225", tokyo_done, "2026-12-23"),
            ("HSI", tokyo_done, "2026-12-22"),
            ("HSI", evening, "2026-12-23"),
            ("SOX", evening, "2026-12-22"),
            ("DJI", evening, "2026-12-22"),
        ):
            with self.subTest(code=code, now=now):
                cleaned = ic.clean_closes(raw, ENTRIES[code], now)
                self.assertEqual(str(cleaned.index[-1].date()), last)

    def test_another_series_is_refused_until_replaced_on_purpose(self) -> None:
        self.refresh({"SOX": closes()})
        other = closes(end="2026-12-23", periods=61, base=300)
        self.assertIn("收盘不一致", self.refresh({"SOX": other}).stale["SOX"])
        self.assertEqual(self.refresh({"SOX": other}, replace=True).updated, ["SOX"])
        self.assertEqual(ic.read_closes("SOX", self.root).iloc[0], 300)
        self.assertEqual(self.refresh({"SOX": pd.Series(dtype=float)}, replace=True).stale,
                         {"SOX": "返回为空"})

    def test_history_cannot_shrink_a_little_at_every_refresh(self) -> None:
        full = closes(periods=100)
        self.refresh({"SOX": full})
        for lost in (1, 2, 3):
            self.assertEqual(self.refresh({"SOX": full.drop(full.index[10:10 + lost])}).updated, [])
        self.assertEqual(len(ic.read_closes("SOX", self.root)), 100)

    def test_invented_weekend_rows_are_dropped(self) -> None:
        self.refresh({"SOX": closes()})
        raw = closes()
        raw.loc[pd.Timestamp("2026-12-05")] = 5000.0  # a Saturday
        self.assertEqual(self.refresh({"SOX": raw}).updated, ["SOX"])
        self.assertLess(ic.read_closes("SOX", self.root).max(), 5000)

    def test_unreadable_old_file_is_reported(self) -> None:
        self.path("SOX").parent.mkdir(parents=True)
        self.path("SOX").write_text("date,close\n2026-12-22,n/a?\n", encoding="utf-8")
        self.assertIn("旧文件无法读取", self.refresh({"SOX": closes()}).stale["SOX"])
        self.assertEqual(self.refresh({"SOX": closes()}, replace=True).updated, ["SOX"])


class RejectionTests(unittest.TestCase):
    def test_same_history_with_a_new_day_or_vendor_rounding_is_accepted(self) -> None:
        old = closes()
        self.assertIsNone(ic.rejection(None, old))
        self.assertIsNone(ic.rejection(old, closes(end="2026-12-23", periods=61) * 1.0001))
        self.assertIn("收盘不一致", ic.rejection(old, closes() * 1.0005))

    def test_last_old_close_may_have_been_provisional(self) -> None:
        old = closes()
        old.iloc[-1] *= 1.02
        self.assertIsNone(ic.rejection(old, closes()))
        old.iloc[-2] *= 1.02
        self.assertIn("1 个交易日的收盘不一致", ic.rejection(old, closes()))

    def test_older_or_shorter_history_is_refused(self) -> None:
        old = closes()
        self.assertIn("倒退", ic.rejection(old, old.iloc[:-1]))
        self.assertIn("少了 10 个", ic.rejection(old, old.iloc[10:]))

    def test_any_changed_past_session_is_refused_and_named(self) -> None:
        old = closes()
        day = old.index[20]
        reason = ic.rejection(old, old.drop(day))
        self.assertIn(f"少了 1 个（{day.date()}）", reason)
        self.assertIn("--replace", reason)
        reason = ic.rejection(old.drop(day), old)
        self.assertIn(f"多了 1 个（{day.date()}）", reason)


class SourceTests(unittest.TestCase):
    def test_every_registered_index_has_a_known_source(self) -> None:
        for code, entry in ENTRIES.items():
            with self.subTest(code=code):
                self.assertIn(entry["close_source"]["provider"], ic.PROVIDERS)
                self.assertTrue(entry["close_source"]["symbol"])

    def test_registered_start_is_requested_and_enforced(self) -> None:
        source = mock.Mock(return_value=closes(end="1999-01-08", periods=30))
        with mock.patch.dict(ic.PROVIDERS, {"yahoo": ("Yahoo Finance", source)}):
            got = ic.download(ENTRIES["SOX"])
            ic.download(ENTRIES["SPX"])
        self.assertEqual(str(got.index[0].date()), "1999-01-04")
        self.assertEqual([c.args for c in source.call_args_list],
                         [("^SOX", "1999-01-04"), ("^GSPC", ic.EARLIEST)])

    def test_yahoo_closes_are_taken_unadjusted(self) -> None:
        yahoo = mock.Mock()
        yahoo.download.return_value = pd.concat({"Close": closes().to_frame("^SOX")}, axis=1)
        with mock.patch.dict(sys.modules, {"yfinance": yahoo}):
            self.assertEqual(ic.download_yahoo("^SOX", "1999-01-04").iloc[0], 100.0)
            yahoo.download.return_value = pd.DataFrame()
            self.assertTrue(ic.download_yahoo("^SOX", "1999-01-04").empty)
        self.assertIs(yahoo.download.call_args.kwargs["auto_adjust"], False)

    def test_float32_noise_is_rounded_away(self) -> None:
        raw = pd.Series([10.199999809265137], index=pd.to_datetime(["1938-04-14"]))
        self.assertEqual(ic.clean_closes(raw, ENTRIES["SPX"], NOW).iloc[0], 10.2)

    def test_payloads_of_each_provider(self) -> None:
        cases = {
            "000688": (ic.parse_csindex, {"data": [
                {"tradeDate": "20191231", "indexCode": "000688", "close": 1000.0},
                {"tradeDate": "20200102", "indexCode": "000688", "close": 1019.72}]}),
            "399006": (ic.parse_cnindex, {"data": {  # newest first
                "indexCode": "399006", "item": ["timestamp", "current", "close"],
                "data": [["2020-01-02", 1, 1019.72], ["2019-12-31", 1, 1000.0]]}}),
            "124.HSTECH": (ic.parse_eastmoney, {"data": {
                "code": "HSTECH", "market": 124,
                "klines": ["2019-12-31,1000.00", "2020-01-02,1019.72"]}}),
        }
        for symbol, (parse, payload) in cases.items():
            with self.subTest(symbol=symbol):
                self.assertEqual({str(k.date()): v for k, v in parse(payload, symbol).items()},
                                 {"2019-12-31": 1000.0, "2020-01-02": 1019.72})
                self.assertTrue(parse({"data": None}, symbol).empty)
                with self.assertRaisesRegex(ValueError, f"got {symbol}"):
                    parse(payload, "other")

    def test_csindex_entries_pin_their_start(self) -> None:
        for entry in ENTRIES.values():
            if entry["close_source"]["provider"] == "csindex":
                self.assertIn("start", entry["close_source"])


class LagTests(IndexCloseTestCase):
    def lag(self, last: str) -> str | None:
        return ic.lag(ENTRIES["SOX"], pd.Timestamp(last), self.root, NOW)

    def test_sessions_seen_by_half_the_members_count(self) -> None:
        members = db.constituents(ENTRIES["SOX"])
        self.assertIsNone(self.lag("2026-12-18"))  # no pool, nothing to compare with
        path = cache_paths.daily_bars_dir(self.root) / db.STATUS_NAME
        path.parent.mkdir()

        def store(ahead: int) -> None:
            path.write_text(json.dumps({s: {"last": "2026-12-22" if n < ahead else "2026-12-18"}
                                        for n, s in enumerate(members)}), encoding="utf-8")

        store(1)  # one stray date is not a session
        self.assertIsNone(self.lag("2026-12-18"))
        store(len(members) // 2 - 1)
        self.assertIsNone(self.lag("2026-12-18"))
        path.write_text(json.dumps({members[0]: {"last": "2026-12-22"}}), encoding="utf-8")
        self.assertIsNone(self.lag("2026-12-18"))  # a pool with one member proves nothing
        store(len(members) // 2)
        self.assertIn("2026-12-22", self.lag("2026-12-18"))
        self.assertIsNone(self.lag("2026-12-22"))

    def test_long_silence_is_reported_without_a_pool(self) -> None:
        self.assertIsNone(self.lag("2026-12-11"))
        self.assertIn("13 天", self.lag("2026-12-10"))


class CliTests(IndexCloseTestCase):
    def run_cli(self, *argv: str, data: dict | None = None) -> tuple[int, str]:
        out = io.StringIO()
        defaults = {**ic.refresh.__kwdefaults__, "now": NOW,
                    "fetch": lambda entry: (data or {})[entry["code"]]}
        with (contextlib.redirect_stdout(out), contextlib.redirect_stderr(out),
              mock.patch.object(ic.refresh, "__kwdefaults__", defaults),
              mock.patch.object(ic, "MAX_SILENT_DAYS", 10**6)):  # the CLI uses today's date
            code = ic.main([*argv, "--cache-root", str(self.root)])
        return code, out.getvalue()

    def test_exit_code_follows_the_data(self) -> None:
        self.assertEqual(self.run_cli("show", "--code", "SOX")[0], 1)
        code, text = self.run_cli("fetch", "--code", "sox", data={"SOX": closes()})
        self.assertEqual(code, 0, text)
        self.assertIn("Yahoo Finance ^SOX", text)
        code, text = self.run_cli("fetch", "--code", "SOX", data={"SOX": closes().iloc[:0]})
        self.assertEqual(code, 1)
        self.assertIn("失败 1 个", text)
        self.assertIn("过期：返回为空", text)
        self.assertIn("截止日 2026-12-22", text)

    def test_file_written_before_sources_were_recorded(self) -> None:
        self.path("SOX").parent.mkdir(parents=True)
        self.path("SOX").write_text("date,close\n2026-12-21,1\n2026-12-22,2\n", encoding="utf-8")
        code, text = self.run_cli("show", "--code", "SOX")
        self.assertEqual(code, 0)
        self.assertIn("来源 未记录", text)

    def test_replace_needs_explicit_codes(self) -> None:
        with self.assertRaises(SystemExit):
            self.run_cli("fetch", "--all", "--replace")

    def test_locked_cache_exits_with_error(self) -> None:
        with cache_paths.refresh_lock(self.root):
            code, text = self.run_cli("fetch", "--code", "SOX", data={"SOX": closes()})
        self.assertEqual(code, 2)
        self.assertIn("another refresh", text)


if __name__ == "__main__":
    unittest.main()

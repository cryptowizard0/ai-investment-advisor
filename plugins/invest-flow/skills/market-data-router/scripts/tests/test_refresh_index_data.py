import contextlib
import io
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cache_paths  # noqa: E402
import daily_bars as db  # noqa: E402
import index_closes as ic  # noqa: E402
import index_valuation as iv  # noqa: E402
import refresh_index_data as rid  # noqa: E402

NOW = datetime(2026, 12, 23, 23, 0, tzinfo=timezone.utc)  # every market closed
ENTRIES = {entry["code"]: entry for entry in db.load_registry()}


def frame(days: int = 60) -> pd.DataFrame:
    index = pd.bdate_range(end="2026-12-23", periods=days)
    return pd.DataFrame({"close": [100.0 + n for n in range(days)], "volume": 1000.0}, index=index)


class RefreshAllTests(unittest.TestCase):
    """The real modules run; only the three network calls are replaced."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "cache"
        self.asked: list[str] = []
        self.broken: set[str] = set()  # symbols, index codes or StockCheck symbols
        series = iv.Series([date(2026, 12, 4), date(2026, 12, 11)], [20.0, 21.0])

        self.offline: str | None = None  # every bar download raises this
        self.during_bars = lambda: None

        def bars(wanted: list[str], start: str) -> dict[str, pd.DataFrame]:
            self.during_bars()
            if self.offline:
                raise RuntimeError(self.offline)
            print("vendor noise", file=sys.stderr)
            self.asked += wanted
            return {s: frame() for s in wanted if s not in self.broken}

        def closes(entry: dict) -> pd.Series:
            return frame()["close"].iloc[:0 if entry["code"] in self.broken else None]

        def page(symbol: str) -> str:
            self.asked.append(symbol)
            if symbol in self.broken:
                raise RuntimeError("no route")
            return symbol

        def nikkei_series(metric: str, months: list[tuple[int, int]], fetch_month) -> iv.Series:
            key = f"N225:{metric}"
            self.asked.append(key)
            if "N225" in self.broken or key in self.broken:
                raise RuntimeError("no route")
            return series

        for patcher in (
                mock.patch.object(ic.time, "sleep"),  # the shared time module
                mock.patch.object(ic, "MAX_SILENT_DAYS", 10**6),  # the CLI uses today's date
                mock.patch.object(ic.refresh, "__kwdefaults__", {
                    **ic.refresh.__kwdefaults__, "now": NOW, "fetch": closes}),
                mock.patch.object(db.refresh, "__kwdefaults__", {
                    **db.refresh.__kwdefaults__, "now": NOW, "download": bars}),
                mock.patch.object(iv, "fetch_stockcheck_html", page),
                mock.patch.object(iv, "parse_stockcheck",
                                  lambda html: {"pe": series, "pb": series}),
                mock.patch.object(iv, "_fetch_nikkei_series", nikkei_series)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = rid.main([*argv, "--cache-root", str(self.root)])
        return code, out.getvalue()

    def log(self) -> str:
        return (self.root / rid.LOG_NAME).read_text(encoding="utf-8")

    def test_empty_cache_gets_everything_the_monitors_read(self) -> None:
        code, text = self.run_cli("--all")
        self.assertEqual(code, 0, text)
        for index in ENTRIES:
            self.assertTrue(cache_paths.index_close_path(index, self.root).exists(), index)
            for metric in iv.STOCKCHECK_METRICS:
                self.assertTrue(iv.series_path(
                    cache_paths.index_valuation_dir(self.root), index, metric).exists(), index)
        members = {s for entry in ENTRIES.values() for s in db.constituents(entry)}
        self.assertEqual({p.stem for p in cache_paths.daily_bars_dir(self.root).glob("*.csv")},
                         members)
        expected_val_calls = sum(
            len(iv.STOCKCHECK_METRICS) if e["valuation_code"] in iv.NIKKEI_CODES else 1
            for e in ENTRIES.values()
        )
        self.assertEqual(len(self.asked), len(members) + expected_val_calls)  # nothing asked twice
        self.assertIn("SOX：收盘 2026-12-23，日线 2026-12-23，估值 2026-12-11", text)

    def test_only_the_wanted_index_is_refreshed(self) -> None:
        self.assertEqual(self.run_cli("--code", "sox")[0], 0)
        self.assertEqual(sorted(self.asked), sorted([*db.constituents(ENTRIES["SOX"]), "SOX.GI"]))

    def test_vendor_output_goes_to_the_log_only(self) -> None:
        _, text = self.run_cli("--code", "SOX")
        self.assertNotIn("vendor noise", text)
        self.assertIn("vendor noise", self.log())

    def test_a_shared_stock_that_fails_is_listed_once_with_its_indices(self) -> None:
        self.run_cli("--code", "SOX", "--code", "NDX")
        path = db.bars_path("NVDA", self.root)
        before = path.read_bytes()
        self.broken = {"NVDA"}
        code, text = self.run_cli("--code", "SOX", "--code", "NDX")
        self.assertEqual((code, path.read_bytes()), (1, before))
        self.assertEqual(text.count("NVDA"), 1)
        self.assertIn("成分股日线 [SOX、NDX] 过期 NVDA：返回为空（保留至 2026-12-23）", text)

    def test_failed_closes_and_valuations_do_not_stop_the_rest(self) -> None:
        self.broken = {"SOX", "NDX.GI"}
        code, text = self.run_cli("--code", "SOX", "--code", "NDX")
        self.assertEqual(code, 1)
        self.assertIn("指数收盘 [SOX] 没有收盘数据：返回为空", text)
        self.assertIn("估值 [NDX] 抓取出错：RuntimeError: no route", text)
        self.assertIn("SOX：收盘 无，日线 2026-12-23，估值 2026-12-11", text)
        self.assertIn("NDX：收盘 2026-12-23，日线 2026-12-23，估值 无", text)

    def test_long_problem_lists_are_cut_on_the_terminal_but_not_in_the_log(self) -> None:
        members = db.constituents(ENTRIES["SOX"])
        self.broken = set(members)
        code, text = self.run_cli("--code", "SOX")
        self.assertEqual(code, 1)
        self.assertEqual(text.count("缺文件"), rid.MAX_LISTED)
        self.assertIn(f"另有 {len(members) - rid.MAX_LISTED} 条", text)
        for symbol in members:
            self.assertIn(f"缺文件 {symbol}：返回为空\n", self.log())

    def test_the_log_says_why_a_first_download_failed(self) -> None:
        self.offline = "HTTP 429"
        code, text = self.run_cli("--code", "SOX")
        self.assertEqual(code, 1)
        for symbol in db.constituents(ENTRIES["SOX"]):
            self.assertIn(f"缺文件 {symbol}：抓取出错：RuntimeError: HTTP 429\n", self.log())

    def test_damaged_valuation_metadata_only_fails_its_own_index(self) -> None:
        self.run_cli("--code", "SOX", "--code", "NDX")
        meta = iv.meta_path(cache_paths.index_valuation_dir(self.root), "SOX")
        for damaged in (meta.read_text(encoding="utf-8")[:20], "[]"):
            meta.write_text(damaged, encoding="utf-8")
            for options in ([], ["--force"]):
                with self.subTest(damaged=damaged, options=options):
                    code, text = self.run_cli("--code", "SOX", "--code", "NDX", *options)
                    self.assertEqual(code, 1)
                    self.assertIn(f"估值 [SOX] 元数据无法读取：{meta}", text)
                    self.assertIn("SOX：收盘 2026-12-23，日线 2026-12-23，估值 无法读取", text)
                    self.assertIn("NDX：收盘 2026-12-23，日线 2026-12-23，估值 2026-12-11", text)
                    self.assertIn("更新 1 个" if options else "跳过 1 个", text.split("估值：")[1])
                    self.assertEqual(meta.read_text(encoding="utf-8"), damaged)

    def test_valuations_are_skipped_within_a_week_unless_forced(self) -> None:
        self.run_cli("--code", "SOX")
        self.asked.clear()
        self.assertIn("跳过 1 个", self.run_cli("--code", "SOX")[1])
        self.assertNotIn("SOX.GI", self.asked)
        self.assertIn("跳过 0 个", self.run_cli("--code", "SOX", "--force")[1])
        self.assertIn("SOX.GI", self.asked)

    def test_another_refresh_in_progress_exits_with_two(self) -> None:
        for locked in (self.root, cache_paths.index_valuation_dir(self.root)):
            with self.subTest(locked=locked), cache_paths.refresh_lock(locked):
                code, text = self.run_cli("--code", "SOX")
                self.assertEqual(code, 2)
                self.assertIn("another refresh", text)
                self.assertEqual(self.asked, [])
                self.assertFalse(cache_paths.index_close_path("SOX", self.root).exists())

    def test_no_other_refresh_gets_in_before_the_end(self) -> None:
        taken = []

        def intrude() -> None:
            for path in (self.root, cache_paths.index_valuation_dir(self.root)):
                with self.assertRaises(cache_paths.RefreshLocked), cache_paths.refresh_lock(path):
                    pass
                taken.append(path)

        self.during_bars = intrude
        code, text = self.run_cli("--code", "SOX")
        self.assertEqual((code, len(taken)), (0, 2), text)
        for path in taken:  # free again afterwards
            with cache_paths.refresh_lock(path):
                pass

    def test_shared_directory_comes_from_the_environment(self) -> None:
        with (mock.patch.dict("os.environ", {cache_paths.CACHE_DIR_ENV: str(self.root)}),
              contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(rid.main(["--code", "SOX"]), 0)
        self.assertTrue(cache_paths.index_close_path("SOX", self.root).exists())
        self.assertTrue((cache_paths.index_valuation_dir(self.root) / "SOX-pe.csv").exists())

    def test_an_index_must_be_named(self) -> None:
        for argv in ([], ["--code", "COMP"]):
            with self.subTest(argv=argv), self.assertRaisesRegex(SystemExit, "--all or --code"):
                self.run_cli(*argv)


class ValuationCellTests(unittest.TestCase):
    def test_a_source_that_lags_is_pointed_out(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            iv.store(Path(tmp), "SPX", "pe", iv.Series([date(2026, 11, 6)], [22.9]), source="s",
                     caliber="c", frequency="周度", url=None)
            self.assertEqual(rid.valuation_cell("SPX", Path(tmp), date(2026, 11, 20)), "2026-11-06")
            self.assertEqual(rid.valuation_cell("SPX", Path(tmp), date(2026, 11, 21)),
                             "2026-11-06（超过 14 天）")
            self.assertEqual(rid.valuation_cell("NDX", Path(tmp), date(2026, 11, 21)), "无")


if __name__ == "__main__":
    unittest.main()

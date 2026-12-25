from __future__ import annotations

import contextlib
import copy
import io
import json
import re
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import check_rulers as cr  # noqa: E402
import gold  # noqa: E402
import render_gold as rg  # noqa: E402

INDICATORS = gold.load_indicators()
IDS = [r["id"] for r in INDICATORS]
TEMPLATE = SCRIPTS.parent / "assets" / "notes-template.json"
DAY1, DAY2 = "2026-12-18", "2026-12-25"
TODAY = date(2026, 12, 25)
NIGHT = datetime(2026, 12, 24, 23, tzinfo=gold.NEW_YORK)


def daily(end: date, days: int, value) -> dict[date, float]:
    """``value(age)`` for every calendar day; age 0 is ``end``."""
    return {end - timedelta(days=age): float(value(age)) for age in range(days, -1, -1)}


class FakeFeeds(gold.Feeds):
    """Real caching and date rules over made-up series; a listed source raises instead."""

    def __init__(self, today: date = TODAY, broken: tuple[str, ...] = (), now: datetime = NIGHT) -> None:
        super().__init__(today, now)
        self.broken = broken
        self.end = today - timedelta(days=1)

    def _serve(self, source: str, points: dict) -> dict:
        def load() -> dict:
            if source in self.broken:
                raise OSError(f"{source} down")
            return points
        return self._once((source,), load)

    def treasury(self, kind: str, column: str) -> dict:
        if "real" in kind:
            return self._serve("real", daily(self.end, 90, lambda age: 2.87 if age < 30 else 2.73))
        return self._serve("nominal", daily(self.end, 90, lambda age: 4.48))

    def cot(self, contract: str, years: int) -> dict:
        weeks = {self.end - timedelta(days=7 * k): (1000, 400 - k, 100) for k in range(300)}
        return self._serve("cftc", weeks)

    def closes(self, symbol: str, days: int) -> dict:
        price = {"GC=F": 3646.7, "SI=F": 42.753, "GCG27.CMX": 3646.7, "GCJ27.CMX": 3676.5, "SIH27.CMX": 42.753}.get(symbol, 100.0)
        return self._serve(symbol, daily(self.end, 4000, lambda age: price))

    def index_closes(self, code: str) -> dict:
        return self._serve("spx", daily(self.end, 4000, lambda age: 7378.44))


def run_rows(day: str, share: float, **extra) -> list[dict]:
    """One run with every indicator ``share`` of the way from safe to risky."""
    rows = [{"id": r["id"], "value": r["risk_low"] + (r["risk_high"] - r["risk_low"]) * share} for r in INDICATORS]
    return [{"run_date": day, "asof": day, "source": "测试来源", "url": "https://example.com/a", **extra, **row}
            for row in [*rows, {"id": gold.PRICE, "value": 3000 + share * 1000}]]


def valid_notes(day: str = DAY2, view: str = "持平") -> dict:
    notes = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    notes["analysis_date"] = day
    notes["sources"][0]["url"] = "https://example.com/b"
    for a in notes["anchors"]:
        a.update(date=day, url="https://example.com/c")
    for v in notes["verdicts"]:
        v["view"] = view
    return notes


class RuleTests(unittest.TestCase):
    def test_packaged_indicators(self) -> None:
        self.assertEqual({r["id"]: r["weight"] for r in INDICATORS}, {
            "real_yield": 15, "real_yield_30d": 15, "mm_net_pct": 30, "gold_silver": 10,
            "silver_lead": 10, "futures_excess": 10, "gold_spx": 10})
        self.assertEqual({r["pillar"] for r in INDICATORS}, {"利率侵蚀", "多头拥挤", "白银投机", "期货溢价", "相对估值"})

    def test_advice_words(self) -> None:
        for text in ("现在就减仓到三成，跌破 3,400 清仓", "买入 4 月看跌 3300 对冲", "仓位降到三成", "建议持有", "跟随对冲基金减仓",
                     "对冲基金仓位偏高，我们先减仓", "看涨期权"):
            self.assertTrue(gold.advice_in(text), text)
        for text in ("对冲基金仓位占总持仓 28.5%", "对冲基金正在减仓", "央行继续加仓黄金", "净多头持仓位于五年 67 分位", "FOMC 意外加息"):
            self.assertIsNone(gold.advice_in(text), text)

    def test_zones(self) -> None:
        for score, code in ((29.9, "calm"), (30, "watch"), (59.9, "watch"), (60, "alert"), (80, "danger")):
            self.assertEqual(gold.ac.zone(score, gold.ZONES), code)

    def test_contracts_skip_the_delivery_month(self) -> None:
        for day, root, months, expected in (
                (date(2026, 12, 25), "GC", "GJMQVZ", ["GCG27.CMX", "GCJ27.CMX"]),
                (date(2027, 1, 31), "GC", "GJMQVZ", ["GCG27.CMX", "GCJ27.CMX"]),
                (date(2027, 2, 1), "GC", "GJMQVZ", ["GCJ27.CMX", "GCM27.CMX"]),
                (date(2027, 11, 30), "GC", "GJMQVZ", ["GCZ27.CMX", "GCG28.CMX"]),
                (date(2026, 12, 25), "SI", "HKNUZ", ["SIH27.CMX", "SIK27.CMX"])):
            with self.subTest(day=day, root=root):
                self.assertEqual([s for s, _ in gold.contracts(root, months, day, 2)], expected)

    def test_only_finished_sessions_count(self) -> None:
        today = date(2026, 12, 23)
        for hour, day, expected in ((16, today, False), (17, today, True), (18, date(2026, 12, 24), False), (9, date(2026, 12, 22), True)):
            self.assertEqual(gold.finished(day, datetime(2026, 12, 23, hour, tzinfo=gold.NEW_YORK)), expected)


class SourceTests(unittest.TestCase):
    def test_treasury_csv(self) -> None:
        text = 'Date,"5 YR","10 YR"\n12/24/2026,2.70,2.87\n12/23/2026,2.69,\n'
        self.assertEqual(gold.parse_treasury(text, "10 YR"), {date(2026, 12, 24): 2.87})
        with self.assertRaises(ValueError):
            gold.parse_treasury("<!doctype html>", "10 YR")

    def test_january_uses_last_year_until_the_new_file_exists(self) -> None:
        def get(url: str, params: dict, missing_ok: bool = False):
            self.assertTrue(missing_ok)
            return None if "/2027/" in url else mock.Mock(text='Date,"10 YR"\n12/31/2026,2.9\n')
        with mock.patch.object(gold, "http_get", get):
            self.assertEqual(gold.Feeds(date(2027, 1, 2), NIGHT).treasury("x", "10 YR"), {date(2026, 12, 31): 2.9})

    def test_cot_rows(self) -> None:
        row = {"report_date_as_yyyy_mm_dd": "2026-12-21T00:00:00.000", "open_interest_all": "370718",
               "m_money_positions_long_all": "129294", "m_money_positions_short_all": "23643"}
        with mock.patch.object(gold, "http_get", return_value=mock.Mock(json=lambda: [row])) as get:
            self.assertEqual(gold.Feeds(TODAY, NIGHT).cot("088691", 5), {date(2026, 12, 21): (370718, 129294, 23643)})
        self.assertIn("'088691'", get.call_args.args[1]["$where"])

    def test_index_closes_come_from_the_shared_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict("os.environ", {"INVESTFLOW_CACHE_DIR": tmp}):
            with self.assertRaisesRegex(ValueError, "index_closes.py fetch --code SPX"):
                gold.Feeds(TODAY, NIGHT).index_closes("SPX")
            path = Path(tmp) / "index-cycle" / "SPX-close.csv"
            path.parent.mkdir()
            path.write_text("date,close\n2026-12-23,7378.44\n2026-12-28,1\n", encoding="utf-8")
            self.assertEqual(gold.Feeds(TODAY, NIGHT).index_closes("SPX"), {date(2026, 12, 23): 7378.44})
            status = path.with_name("_status.json")
            status.write_text(json.dumps({"SPX": {"status": "stale", "reason": "timeout"}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "更新 SPX 失败：timeout"):
                gold.Feeds(TODAY, NIGHT).index_closes("SPX")

    def test_a_source_is_asked_once(self) -> None:
        feeds, load = gold.Feeds(TODAY, NIGHT), mock.Mock(side_effect=OSError("down"))
        for _ in range(2):
            with self.assertRaises(OSError):
                feeds._once(("x",), load)
        load.assert_called_once()


class ReadingTests(unittest.TestCase):
    def read(self, feeds: gold.Feeds | None = None) -> dict[str, dict]:
        rows, failures = gold.collect(feeds or FakeFeeds(), INDICATORS, {})
        self.assertEqual(failures, [])
        return {r["id"]: r for r in rows}

    def test_values(self) -> None:
        rows = self.read()
        self.assertEqual({k: r["value"] for k, r in rows.items() if k not in ("mm_net_pct", "gold_spx")}, {
            "real_yield": 2.87, "real_yield_30d": 14, "gold_silver": 85.3, "silver_lead": 0, "futures_excess": 0.58, "gold_close": 3646.7})
        self.assertGreater(rows["mm_net_pct"]["value"], 99)  # the newest share is the highest of the window
        self.assertEqual(rows["gold_spx"]["value"], 0)  # nothing lies strictly below a flat series
        for row in rows.values():
            self.assertEqual(row["asof"], "2026-12-24")
            self.assertRegex(row["source"], "[\u4e00-\u9fff]")
            self.assertRegex(row["url"], r"^https://\S+$")

    def test_premium_is_net_of_the_bill_rate(self) -> None:
        row = self.read()["futures_excess"]
        self.assertIn("年化溢价 5.06%；财政部 2 个月期利率 4.48%", row["source"])
        self.assertTrue(any("home.treasury.gov" in s["url"] for s in row["also"]))

    def test_percentile_window_sets_the_download(self) -> None:
        feeds = FakeFeeds()
        with mock.patch.object(feeds, "closes", wraps=feeds.closes) as closes, self.assertRaisesRegex(ValueError, "不足 15 年"):
            gold.read_gold_spx(feeds, "GC=F", "SPX", 15)
        self.assertGreater(closes.call_args.args[1], 15 * 365)

    def test_silver_lead_ignores_the_roll_of_the_continuous_contract(self) -> None:
        feeds = FakeFeeds()
        feeds._serve("SI=F", daily(feeds.end, 4000, lambda age: 42.753 if age == 0 else 40.0))
        self.assertEqual(self.read(feeds)["silver_lead"]["value"], 0)

    def test_positions_rank_by_share_not_contracts(self) -> None:
        end = TODAY - timedelta(days=4)
        # The newest week has the most contracts but the smallest share of a larger market.
        weeks = {end - timedelta(days=7 * k): (4000, 500, 100) if k == 0 else (1000, 400, 100) for k in range(300)}
        feeds = FakeFeeds()
        feeds._serve("cftc", weeks)
        self.assertEqual(self.read(feeds)["mm_net_pct"]["value"], 0)

    def test_short_history_gives_no_percentile(self) -> None:
        with self.assertRaisesRegex(ValueError, "不足 5 年"):
            gold.percentile(daily(TODAY, 1000, lambda age: age), 5)

    def test_one_broken_source_leaves_the_others(self) -> None:
        last = {r["id"]: r for r in run_rows(DAY1, 0.5)}
        for broken, hit in ((("cftc",), {"mm_net_pct"}), (("real",), {"real_yield", "real_yield_30d"}), (("nominal",), {"futures_excess"}),
                            (("spx",), {"gold_spx"}), (("SI=F",), {"gold_silver"}), (("SIH27.CMX",), {"silver_lead"}),
                            (("GC=F",), {"gold_silver", "gold_spx", gold.PRICE})):
            with self.subTest(broken=broken):
                rows, failures = gold.collect(FakeFeeds(broken=broken), INDICATORS, last)
                self.assertEqual(({r["id"] for r in rows if r.get("failed")}, len(rows), len(failures)), (hit, 8, len(hit)))
                for row in rows:
                    self.assertEqual(row["asof"], DAY1 if row["id"] in hit else "2026-12-24")

    def test_implausible_or_older_data_counts_as_a_failure(self) -> None:
        last = {r["id"]: r for r in run_rows(DAY1, 0.5)}
        feeds = FakeFeeds()
        feeds._serve("real", daily(feeds.end, 90, lambda age: 287))
        rows, failures = gold.collect(feeds, INDICATORS, last)
        self.assertIn("超出合理范围", failures[0])
        self.assertEqual(rows[0]["value"], last["real_yield"]["value"])
        last["mm_net_pct"]["asof"] = "2026-12-25"
        self.assertIn("还旧", gold.collect(FakeFeeds(), INDICATORS, last)[1][0])


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name) / "readings.json"

    def cli(self, *args: str, broken: tuple[str, ...] = ()) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.object(gold, "Feeds", lambda day: FakeFeeds(day, broken)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = gold.main(["--cache", str(self.cache), *args])
        return code, out.getvalue()

    def history(self) -> list[dict]:
        return gold.ac.load_readings(self.cache)

    def test_first_run_stops_when_anything_is_missing(self) -> None:
        code, text = self.cli("record", "--date", DAY1, broken=("cftc",))
        self.assertEqual((code, self.cache.exists()), (1, False))
        self.assertIn("对冲基金净多头分位", text)
        self.assertEqual(self.cli("record", "--date", DAY1)[0], 0)
        self.assertEqual({r["id"] for r in self.history()}, {*IDS, gold.PRICE})

    def test_history_only_grows(self) -> None:
        self.cli("record", "--date", DAY1)
        first = self.history()
        self.assertEqual(self.cli("record", "--date", DAY2, broken=("cftc",))[0], 0)
        self.assertEqual(self.history()[:8], first)
        self.assertEqual([r["id"] for r in self.history() if r.get("failed")], ["mm_net_pct"])
        before = self.cache.read_text(encoding="utf-8")
        for args in (("--date", DAY2), ("--date", "2026-12-20"), ("--date", DAY1, "--replace")):
            self.assertEqual(self.cli("record", *args)[0], 1)
        self.assertEqual(self.cache.read_text(encoding="utf-8"), before)

    def test_replace_corrects_the_newest_run_only(self) -> None:
        self.cli("record", "--date", DAY1)
        self.cli("record", "--date", DAY2, broken=("cftc",))
        self.assertEqual(self.cli("record", "--date", DAY2, "--replace")[0], 0)
        self.assertEqual((len(self.history()), [r for r in self.history() if r.get("failed")]), (16, []))

    def test_replace_never_keeps_the_reading_it_should_correct(self) -> None:
        self.cli("record", "--date", DAY1)
        wrong = self.history()
        wrong[0]["value"] = 5.0
        gold.ac.save_json(self.cache, wrong)
        self.assertEqual(self.cli("record", "--date", DAY1, "--replace", broken=("real",))[0], 1)
        self.assertEqual(self.history(), wrong)  # the first run has nothing earlier to carry
        self.assertEqual(self.cli("record", "--date", DAY1, "--replace")[0], 0)
        self.cli("record", "--date", DAY2)
        rows = self.history()
        rows[8]["value"] = 5.0
        gold.ac.save_json(self.cache, rows)
        self.assertEqual(self.cli("record", "--date", DAY2, "--replace", broken=("real",))[0], 0)
        fixed = self.history()[8]
        self.assertEqual((fixed["id"], fixed["value"], fixed["asof"], bool(fixed["failed"])), ("real_yield", 2.87, "2026-12-17", True))

    def test_trigger_must_not_carry_advice(self) -> None:
        code, text = self.cli("record", "--date", DAY1, "--trigger", "金价跌破 3,400，先减仓")
        self.assertEqual((code, self.cache.exists()), (1, False))
        self.assertIn("减仓", text)

    def test_shared_cache_is_readable_by_others(self) -> None:
        self.cli("record", "--date", DAY1)
        self.assertEqual(self.cache.stat().st_mode & 0o777, 0o644)

    def test_nothing_is_recorded_when_every_source_fails(self) -> None:
        self.cli("record", "--date", DAY1)
        every = ("real", "nominal", "cftc", "spx", "GC=F", "SI=F", "GCG27.CMX", "GCJ27.CMX", "SIH27.CMX")
        self.assertEqual(self.cli("record", "--date", DAY2, broken=every)[0], 1)
        self.assertEqual(len(self.history()), 8)

    def test_event_run_needs_a_reason_and_keeps_the_weekly_schedule(self) -> None:
        self.assertEqual(self.cli("due", "--date", DAY1)[0], 0)
        self.cli("record", "--date", DAY1)
        self.assertEqual(self.cli("due", "--date", "2026-12-23")[0], gold.NOT_DUE)
        self.assertEqual(self.cli("record", "--date", "2026-12-23")[0], gold.NOT_DUE)
        self.assertEqual(self.cli("record", "--date", "2026-12-23", "--trigger", " ")[0], gold.NOT_DUE)
        self.assertEqual(self.cli("record", "--date", "2026-12-23", "--trigger", "FOMC 意外加息")[0], 0)
        self.assertEqual(self.cli("record", "--date", "2026-12-23", "--replace")[0], 0)
        summary = json.loads(self.cli("show", "--date", "2026-12-23")[1])
        self.assertEqual((summary["trigger"], summary["previous_run"]), ("FOMC 意外加息", DAY1))
        self.assertEqual(self.cli("due", "--date", DAY2)[0], 0)


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "readings.json"
        self.save(run_rows(DAY1, 0.5) + run_rows(DAY2, 0.7))

    def save(self, rows: list[dict]) -> None:
        gold.ac.save_json(self.cache, rows)

    def render(self, notes: dict) -> tuple[int, str]:
        path = self.root / "notes.json"
        path.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = rg.main(["--notes", str(path), "--cache", str(self.cache), "--out-dir", str(self.root / "out")])
        return code, err.getvalue()

    def read(self, ext: str, day: str = DAY2) -> str:
        return (self.root / "out" / f"monitor-gold-{day}.{ext}").read_text(encoding="utf-8")

    def test_matched_set_is_never_overwritten(self) -> None:
        self.assertEqual([self.render(valid_notes())[0] for _ in range(2)], [0, 0])
        self.assertEqual({p.name for p in (self.root / "out").iterdir()},
                         {f"monitor-gold-{DAY2}{n}.{e}" for n in ("", "(1)") for e in ("md", "html", "json")})
        snap = json.loads(self.read("json"))
        self.assertEqual((snap["schema_version"], snap["state"], snap["state_label"], snap["summary"]["zone"], snap["data_date"]),
                         (1, "alert", "高风险", "alert", DAY2))
        for ext in ("md", "html"):
            text = self.read(ext)
            for expected in ("【区间变化】中等风险 → 高风险", "历次风险分", "变化最大的两个指标", "$3,700"):
                self.assertIn(expected, text)

    def test_advice_stays_in_the_markdown(self) -> None:
        notes = valid_notes()
        secrets = {"stop_loss": "3,411 美元", "position": "现货三成七", "options": "GCM27 行权价 3322", "invalid_if": "破 3,999"}
        notes["strategy"] = {"stance": "减仓", **secrets}
        self.assertEqual(self.render(notes)[0], 0)
        for text in (*secrets.values(), "减仓", "作者：InvestmentFlow"):
            self.assertIn(text, self.read("md"))
        for ext in ("html", "json"):
            for text in (*secrets.values(), "减仓", "止损", "仓位", "期权", "strategy"):
                self.assertNotIn(text, self.read(ext))

    def test_advice_elsewhere_is_refused(self) -> None:
        for path, value in ((("headline",), "跌破 3,400 就止损"), (("points", 0, "detail"), "买看跌期权"), (("watch", 1), "仓位降到三成"),
                            (("comments", "gold_silver"), "建议减持白银"), (("points", 0, "text"), "跌破 3,400 清仓"), (("missing", 0), "止盈价没查到")):
            with self.subTest(path=path):
                notes = node = valid_notes()
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = value
                code, text = self.render(notes)
                self.assertEqual((code, text.count("\n- ")), (1, 1))
        self.assertFalse((self.root / "out").exists())

    def test_problems_are_listed_together(self) -> None:
        self.assertEqual(rg.validate_notes(valid_notes(), INDICATORS), [])
        notes = copy.deepcopy(valid_notes())
        notes["headline"] = "长" * 41
        notes["verdicts"].pop()
        notes["anchors"][0].update(strength="很强", url="x")
        notes["strategy"].update(stance="梭哈", options="")
        self.assertEqual(len(rg.validate_notes(notes, INDICATORS)), 6)
        notes.update(anchors="x", strategy=None, comments=1, points=None)
        self.assertTrue(rg.validate_notes(notes, INDICATORS))

    def test_failed_source_is_named_and_differs_from_no_new_data(self) -> None:
        second = [{**r, "run_date": DAY2} for r in run_rows(DAY1, 0.5)]
        second[2]["failed"] = "503"
        self.save(run_rows(DAY1, 0.5) + second)
        self.render(valid_notes())
        for ext in ("md", "html"):
            text = self.read(ext)
            self.assertIn("这些读数本次取数失败，沿用上次：对冲基金净多头分位", text)
            self.assertEqual((text.count("取数失败，沿用上次"), text.count("没有新数据，与上次相同")), (2, 6))

    def test_every_source_is_linked(self) -> None:
        links = [{"title": "国债利率", "url": "https://example.com/bill"}]
        self.save([{**r, **({"also": links} if r["id"] == "futures_excess" else {})} for r in run_rows(DAY2, 0.5)])
        self.render(valid_notes())
        self.assertIn("、[国债利率](https://example.com/bill)", self.read("md"))
        self.assertIn('<a href="https://example.com/bill"', self.read("html"))

    def test_trigger_with_advice_is_refused(self) -> None:
        self.save(run_rows(DAY2, 0.5, trigger="先清仓"))
        self.assertEqual(self.render(valid_notes())[0], 1)
        self.assertFalse((self.root / "out").exists())

    def test_trigger_is_shown(self) -> None:
        self.save(run_rows(DAY1, 0.5) + run_rows(DAY2, 0.5, trigger="CPI <意外>"))
        self.render(valid_notes())
        self.assertIn("CPI <意外>", self.read("md"))
        self.assertIn("本次为提前更新：CPI &lt;意外&gt;", self.read("html"))

    def test_first_run_has_no_comparison(self) -> None:
        self.assertEqual(self.render(valid_notes(DAY1))[0], 0)
        self.assertIn("首次记录", self.read("md", DAY1))
        self.assertNotIn("变化最大的两个指标", self.read("html", DAY1))

    def test_page_is_self_contained_and_escapes_notes(self) -> None:
        notes = valid_notes()
        notes["anchors"][0]["reason"] = "<script>alert(1)</script>"
        self.render(notes)
        page = self.read("html")
        self.assertNotIn("<script", page)
        self.assertIsNone(re.search(r'(?:src|<link[^>]*href)="?https?:|url\(', page))

    def test_verdict_change_follows_the_earlier_snapshot(self) -> None:
        self.render(valid_notes(DAY1, "升温"))
        self.render(valid_notes(DAY2, "降温"))
        snap = json.loads(self.read("json"))
        self.assertEqual((snap["compared_with"], {v["change"] for v in snap["notes"]["verdicts"]}), (DAY1, {"下调"}))

    def test_missing_run_writes_nothing(self) -> None:
        self.assertEqual(self.render(valid_notes("2026-12-22"))[0], 1)
        self.assertFalse((self.root / "out").exists())


class RulerCheckTests(unittest.TestCase):
    def test_replay_sees_only_the_past(self) -> None:
        feeds = FakeFeeds()
        history = cr.History(date(2026, 11, 1), feeds.end, NIGHT)
        real = daily(feeds.end, 90, lambda age: 9 if age < 5 else 1)
        history.treasury = lambda kind, column: real
        history.cot, history.closes, history.index_closes = feeds.cot, feeds.closes, feeds.index_closes
        used = [r for r in INDICATORS if r["id"] != cr.SKIPPED]
        weeks = cr.replay(history, used, date(2026, 12, 5), feeds.end)
        self.assertEqual([w["real_yield"] for w in weeks], [1, 1])  # Fridays 11 and 18 December
        text = cr.report(weeks, used)
        self.assertEqual((text.count("\n| ") , "2 周，6 项合成分" in text), (6, True))


if __name__ == "__main__":
    unittest.main()

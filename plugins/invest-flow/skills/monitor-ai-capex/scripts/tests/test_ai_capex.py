from __future__ import annotations

import contextlib
import copy
import io
import json
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import ai_capex as ac  # noqa: E402
import render_ai_capex as rc  # noqa: E402
import gpu_rental as gr  # noqa: E402

INDICATORS = ac.load_indicators()
TEMPLATE = SCRIPTS.parent / "assets" / "notes-template.json"
DAY1, DAY2 = "2026-12-21", "2026-12-24"


def rows(share: float, asof: str, **overrides: float) -> list[dict]:
    """One reading per indicator, each placed ``share`` of the way from safe to risky."""
    return [{"id": r["id"], "value": overrides.get(r["id"], r["risk_low"] + (r["risk_high"] - r["risk_low"]) * share),
             "asof": asof, "source": "测试来源", "url": "https://example.com/a"} for r in INDICATORS]


def stamped(day: str, data: list[dict]) -> list[dict]:
    return [{"run_date": day, **r} for r in data]


def valid_notes(day: str = DAY2, view: str = "持平") -> dict:
    notes = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    notes["analysis_date"] = day
    notes["sources"][0]["url"] = "https://example.com/b"
    for v in notes["verdicts"]:
        v["view"] = view
    return notes


class ScoreTests(unittest.TestCase):
    def test_linear_clamped_and_rounded_half_up(self) -> None:
        for value, low, high, expected in ((100, 100, 400, 0), (400, 100, 400, 100), (999, 100, 400, 100), (0, 100, 400, 0),
                                           (3.5, 5, 2, 50), (6, 5, 2, 0), (1, 5, 2, 100), (12.5, 0, 100, 13)):
            with self.subTest(value=value, low=low, high=high):
                self.assertEqual(ac.risk_score(value, low, high), expected)

    def test_zone_edges_belong_to_the_higher_zone(self) -> None:
        for score, code in ((0, "calm"), (29.9, "calm"), (30, "watch"), (50, "alert"), (69.9, "alert"), (70, "danger"), (100, "danger")):
            self.assertEqual(ac.zone(score), code)

    def test_value_text(self) -> None:
        by_id = {r["id"]: r for r in INDICATORS}
        for name, value, expected in (("gpu_rent_1m", 6.5, "+6.5%"), ("gpu_rent_1m", -0.04, "0.0%"), ("capex_stance", 0, "0分"),
                                      ("capex_stance", -2, "−2分"), ("orcl_cds", 376, "376bp"), ("anth_ipo_disc", -84.2, "−84%")):
            self.assertEqual(ac.value_text(value, by_id[name]), expected)

    def test_packaged_indicators(self) -> None:
        self.assertEqual(len(INDICATORS), 8)
        self.assertEqual(sum(r["weight"] for r in INDICATORS), 100)
        self.assertEqual(ac.pillars_of(INDICATORS), ["融资端", "算力需求", "回报端"])

    def test_dashboard_style_definitions_load_without_the_extra_fields(self) -> None:
        plain = [{k: r[k] for k in ("id", "name", "pillar", "weight", "risk_low", "risk_high", "desc", "how")} for r in INDICATORS]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "indicators.json"
            path.write_text(json.dumps(plain), encoding="utf-8")
            self.assertEqual(ac.summarize(stamped(DAY1, rows(0.5, DAY1)), ac.load_indicators(path), DAY1)["composite"], 50)


class SummaryTests(unittest.TestCase):
    def test_weighted_average_and_pillars(self) -> None:
        data = rows(0, DAY1, orcl_cds=400)
        s = ac.summarize(stamped(DAY1, data), INDICATORS, DAY1)
        self.assertEqual((s["composite"], s["zone"], s["previous"], s["movers"]), (20, "calm", None, []))
        self.assertEqual([p["score"] for p in s["pillars"]], [44.4, 0, 0])

    def test_change_movers_and_crossing(self) -> None:
        history = stamped(DAY1, rows(0.4, DAY1)) + stamped(DAY2, rows(0.4, DAY1, orcl_cds=400, bond_cover=5, anth_ipo_disc=20))
        s = ac.summarize(history, INDICATORS, DAY2)
        self.assertEqual((s["previous"], s["composite"], s["change"]), (40, 49, 9))
        # anth_ipo_disc moved as many points as orcl_cds, but weighs far less.
        self.assertEqual(s["movers"], ["orcl_cds", "bond_cover"])
        self.assertIsNone(rc.crossing(s, rc.STATES))
        s = ac.summarize(stamped(DAY1, rows(0.4, DAY1)) + stamped(DAY2, rows(0.6, DAY2)), INDICATORS, DAY2)
        self.assertEqual(rc.crossing(s, rc.STATES), "【区间变化】留意 → 警戒")

    def test_carried_and_stale_flags(self) -> None:
        history = stamped(DAY1, rows(0.4, "2026-12-01")) + stamped(DAY2, rows(0.4, "2026-12-01", search_yoy=9))
        s = ac.summarize(history, INDICATORS, DAY2)
        flags = {r["id"]: (r["carried"], r["stale"]) for r in s["indicators"]}
        self.assertEqual(flags["orcl_cds"], (True, True))
        self.assertEqual(flags["bond_cover"], (True, False))
        self.assertEqual(flags["search_yoy"], (False, False))
        self.assertEqual(s["stale_weight"], 50)

    def test_later_and_incomplete_runs_are_ignored(self) -> None:
        history = stamped("2026-12-18", rows(0.9, DAY1)[:3]) + stamped(DAY1, rows(0.4, DAY1)) + stamped(DAY2, rows(0.6, DAY2))
        s = ac.summarize(history, INDICATORS, DAY1)
        self.assertEqual((s["composite"], s["previous"], s["history"]), (40, None, [[DAY1, 40]]))
        self.assertIsNone(ac.summarize(history, INDICATORS, "2026-12-18"))


class AutomaticTests(unittest.TestCase):
    def gpu_cache(self, root: Path, sd: float | None, ornn: float | None, late: dict | None = None) -> Path:
        """``late`` maps (source, gpu) to how many days that series lags behind December 23."""
        end = date(2026, 12, 23)
        late = late or {}
        readings = [gr.Reading(end - timedelta(days=back + late.get((source, gpu), 0)), source, gpu, "neocloud",
                               100 + (final - 100) * max(0, 28 - back) / 28, "https://example.com")
                    for source, final in (("silicondata", sd), ("ornn", ornn)) if final for gpu in gr.GPUS for back in range(45)]
        gr.save_cache(root / "series.csv", readings)
        return root / "series.csv"

    def test_gpu_rows_show_disagreement_as_half(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rent, breadth = ac.gpu_rows(self.gpu_cache(Path(tmp), 110, 85), date(2026, 12, 24))
        self.assertAlmostEqual(rent["value"], 10, places=1)
        self.assertEqual((breadth["value"], breadth["asof"]), (50, "2026-12-23"))
        self.assertIn("Ornn 平均 −", rent["source"])

    def test_gpu_dates_come_from_the_contributing_series(self) -> None:
        today = date(2026, 12, 24)
        for late, rent_day, breadth_day in (({("silicondata", "B300"): 19, ("ornn", "H100"): 19}, "2026-12-23", "2026-12-23"),
                                            ({("silicondata", "B300"): 2}, "2026-12-21", "2026-12-21"),
                                            ({("ornn", "H100"): 2}, "2026-12-23", "2026-12-21")):
            with self.subTest(late=late), tempfile.TemporaryDirectory() as tmp:
                rent, breadth = ac.gpu_rows(self.gpu_cache(Path(tmp), 110, 85, late), today)
                self.assertEqual((rent["asof"], breadth["asof"]), (rent_day, breadth_day))

    def test_gpu_links_match_the_index_used(self) -> None:
        sd, ornn = ac.GPU_URLS["silicondata"], ac.GPU_URLS["ornn"]
        stale_sd = {("silicondata", g): 19 for g in ("H100", "H200")}
        for prices, late, expected in (((110, 85), {}, (sd, ornn)), ((110, None), {}, (sd, sd)),
                                       ((None, 110), {}, (ornn, ornn)), ((110, 110), stale_sd, (ornn, sd))):
            with self.subTest(prices=prices, late=late), tempfile.TemporaryDirectory() as tmp:
                data = ac.gpu_rows(self.gpu_cache(Path(tmp), *prices, late), date(2026, 12, 24))
                self.assertEqual(tuple(r["url"] for r in data), expected)

    def test_gpu_rows_refuse_a_missing_or_old_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = self.gpu_cache(Path(tmp), 110, 85)
            for path, day in ((Path(tmp) / "none.csv", date(2026, 12, 24)), (cache, date(2027, 1, 20))):
                with self.subTest(path=path.name), self.assertRaises(ValueError):
                    ac.gpu_rows(path, day)

    def test_draft_prefills_the_last_reading_when_a_source_fails(self) -> None:
        history = stamped(DAY1, rows(0.4, DAY1))
        with mock.patch.object(ac, "ipo_row", side_effect=ValueError("offline")):
            data, failures = ac.draft(history, INDICATORS, date(2026, 12, 24), Path("/nonexistent.csv"))
        self.assertEqual(len(failures), 2)
        self.assertEqual({r["status"] for r in data}, {"待查：沿用上次"})
        self.assertEqual(data[0]["value"], history[0]["value"])
        with mock.patch.object(ac, "ipo_row", side_effect=ValueError("offline")):
            data, _ = ac.draft([], INDICATORS, date(2026, 12, 24), Path("/nonexistent.csv"))
        self.assertTrue(ac.validate_rows(data, date(2026, 12, 24), INDICATORS, {}))


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "readings.json"

    def run_cli(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = ac.main(["--cache", str(self.cache), *args])
        return code, out.getvalue()

    def record(self, day: str, data: list[dict], *flags: str) -> tuple[int, str]:
        (self.root / f"draft-{day}.json").write_text(json.dumps(data), encoding="utf-8")
        return self.run_cli("record", "--date", day, *flags)

    def test_three_day_gate(self) -> None:
        self.assertEqual(self.run_cli("due", "--date", DAY1)[0], 0)
        self.record(DAY1, rows(0.4, DAY1))
        code, text = self.run_cli("due", "--date", "2026-12-23")
        self.assertEqual((code, text.strip()), (ac.NOT_DUE, "距上次更新不足 3 天，跳过"))
        self.assertEqual(self.record("2026-12-23", rows(0.5, DAY1))[0], ac.NOT_DUE)
        self.assertEqual(self.run_cli("due", "--date", DAY2)[0], 0)
        self.assertEqual(self.record("2026-12-23", rows(0.5, DAY1), "--force")[0], 0)

    def test_history_is_append_only(self) -> None:
        self.record(DAY1, rows(0.4, DAY1))
        self.record(DAY2, rows(0.5, DAY2))
        before = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertEqual(self.record(DAY2, rows(0.9, DAY2))[0], 1)
        self.assertEqual(self.record(DAY1, rows(0.9, DAY1), "--replace")[0], 1)
        self.assertEqual(json.loads(self.cache.read_text(encoding="utf-8")), before)
        self.assertEqual(self.record(DAY2, rows(0.9, DAY2), "--replace")[0], 0)
        after = json.loads(self.cache.read_text(encoding="utf-8"))
        self.assertEqual((after[:8], len(after)), (before[:8], 16))
        self.assertEqual(set(after[0]), set(ac.FIELDS))

    def test_bad_rows_are_all_listed_and_nothing_is_written(self) -> None:
        self.record(DAY1, rows(0.4, DAY1))
        before = self.cache.read_text(encoding="utf-8")
        data = rows(0.5, DAY2)
        data[0]["value"] = "376bp"
        data[1]["asof"] = "2026-12-20"
        data[2]["asof"] = "2026-12-25"
        data[3]["url"] = "http://example.com"
        data[4]["source"] = ""
        data.pop()
        code, text = self.record(DAY2, data)
        self.assertEqual((code, text.count("\n- ")), (1, 6))
        self.assertEqual(self.cache.read_text(encoding="utf-8"), before)

    def test_odd_dates_and_types_never_reach_the_history(self) -> None:
        self.record(DAY1, rows(0.4, DAY1))
        before = self.cache.read_text(encoding="utf-8")
        for key, bad in (("asof", "20261224"), ("asof", "2026-W52-4"), ("asof", 20261224), ("source", ["来源"]), ("url", 1)):
            with self.subTest(key=key, bad=bad):
                data = rows(0.5, DAY2)
                data[0][key] = bad
                code, text = self.record(DAY2, data)
                self.assertEqual((code, text.count("\n- ")), (1, 1))
                self.assertEqual(self.cache.read_text(encoding="utf-8"), before)

    def test_history_survives_a_failing_summary(self) -> None:
        self.record(DAY1, rows(0.4, DAY1))
        before = self.cache.read_text(encoding="utf-8")
        with mock.patch.object(ac, "summarize", side_effect=TypeError("boom")), self.assertRaises(TypeError):
            self.record(DAY2, rows(0.5, DAY2))
        self.assertEqual(self.cache.read_text(encoding="utf-8"), before)

    def test_draft_is_not_overwritten(self) -> None:
        (self.root / f"draft-{DAY1}.json").write_text("[]", encoding="utf-8")
        self.assertEqual(self.run_cli("draft", "--date", DAY1)[0], 1)


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "readings.json"
        ac.save_json(self.cache, stamped(DAY1, rows(0.4, DAY1)) + stamped(DAY2, rows(0.6, DAY2)))

    def run_render(self, notes: dict) -> tuple[int, str]:
        path = self.root / "notes.json"
        path.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = rc.main(["--notes", str(path), "--cache", str(self.cache), "--out-dir", str(self.root / "out")])
        return code, err.getvalue()

    def read(self, name: str) -> str:
        return (self.root / "out" / name).read_text(encoding="utf-8")

    def test_template_is_valid_and_problems_are_listed_together(self) -> None:
        self.assertEqual(rc.validate_notes(valid_notes(), INDICATORS), [])
        notes = copy.deepcopy(valid_notes())
        notes["headline"] = "长" * 41
        del notes["comments"]["orcl_cds"]
        notes["comments"]["typo"] = "多余"
        notes["verdicts"][0]["view"] = "看涨"
        notes["verdicts"].reverse()
        notes["watch"].pop()
        self.assertEqual(len(rc.validate_notes(notes, INDICATORS)), 6)
        notes.update(comments="x", verdicts=["y"], points=None, missing="z")
        self.assertTrue(rc.validate_notes(notes, INDICATORS))

    def test_matched_set_with_zone_change(self) -> None:
        self.assertEqual(self.run_render(valid_notes())[0], 0)
        self.assertEqual(self.run_render(valid_notes())[0], 0)
        names = {p.name for p in (self.root / "out").iterdir()}
        self.assertEqual(names, {f"monitor-ai-capex-{DAY2}{n}.{e}" for n in ("", "(1)") for e in ("md", "html", "json")})
        snap = json.loads(self.read(f"monitor-ai-capex-{DAY2}.json"))
        self.assertEqual((snap["state"], snap["state_label"], snap["data_date"]), ("alert", "警戒", DAY2))
        for ext in ("md", "html"):
            text = self.read(f"monitor-ai-capex-{DAY2}.{ext}")
            self.assertIn("【区间变化】留意 → 警戒", text)
            self.assertIn("历次综合系数", text)
            self.assertIn("变化最大的两个指标", text)

    def test_first_run_has_no_comparison(self) -> None:
        self.run_render(valid_notes(DAY1))
        text = self.read(f"monitor-ai-capex-{DAY1}.md")
        self.assertIn("首次记录", text)
        self.assertNotIn("变化最大的两个指标", text)
        self.assertEqual(re.findall(r"^## (.)、", text, re.M), list("一二三四"))
        self.assertNotIn('class="trend"', self.read(f"monitor-ai-capex-{DAY1}.html"))

    def test_page_is_self_contained_and_escapes_notes(self) -> None:
        notes = valid_notes()
        notes["comments"]["orcl_cds"] = "<script>alert(1)</script>"
        self.run_render(notes)
        page = self.read(f"monitor-ai-capex-{DAY2}.html")
        self.assertNotIn("<script", page)
        self.assertIsNone(re.search(r'(?:src|<link[^>]*href)="?https?:', page))
        self.assertNotIn("output/", page)

    def test_shares_add_up_when_weights_do_not(self) -> None:
        custom = [{**r, "weight": r["weight"] * 2} for r in INDICATORS]
        path = self.root / "indicators.json"
        path.write_text(json.dumps(custom), encoding="utf-8")
        summary = ac.summarize(ac.load_readings(self.cache), ac.load_indicators(path), DAY2)
        self.assertEqual([p["share"] for p in summary["pillars"]], [45, 25, 30])
        self.assertEqual(sum(r["share"] for r in summary["indicators"]), 100)
        self.assertIn("融资端 · 占 45%", rc.render_html(summary, {**valid_notes(), "verdicts": [
            {**v, "change": "首次"} for v in valid_notes()["verdicts"]]}, "x.md"))

    def test_warns_next_to_a_zone_line(self) -> None:
        for score, expected in ((50.1, "离 50 的分界"), (48.0, ""), (31.9, "离 30 的分界"), (69, "离 70 的分界")):
            self.assertTrue(rc.edge_text({"composite": score}, ac.ZONES).startswith(expected) and bool(expected) == bool(rc.edge_text({"composite": score}, ac.ZONES)))

    def test_verdict_change_follows_the_earlier_snapshot(self) -> None:
        self.run_render(valid_notes(DAY1, "升温"))
        self.run_render(valid_notes(DAY2, "降温"))
        snap = json.loads(self.read(f"monitor-ai-capex-{DAY2}.json"))
        self.assertEqual((snap["compared_with"], {v["change"] for v in snap["notes"]["verdicts"]}), (DAY1, {"下调"}))

    def test_bad_notes_or_missing_run_write_nothing(self) -> None:
        self.assertEqual(self.run_render({**valid_notes(), "watch": []})[0], 1)
        self.assertEqual(self.run_render(valid_notes("2026-12-22"))[0], 1)
        self.assertFalse((self.root / "out").exists())


if __name__ == "__main__":
    unittest.main()

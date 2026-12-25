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

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import gpu_rental as gr  # noqa: E402
import render_gpu_rental as rr  # noqa: E402
from report_wording import find_banned  # noqa: E402

END = date(2026, 12, 22)
TEMPLATE = SCRIPTS.parent / "assets" / "notes-template.json"


def line(source: str, gpu: str, start: float, end: float, days: int = 45,
         last: date = END) -> list[gr.Reading]:
    """Flat at start until 28 days before the end, then linear to end."""
    out = []
    for back in range(days, -1, -1):
        progress = max(0, 28 - back) / 28
        out.append(gr.Reading(last - timedelta(days=back), source, gpu, "neocloud",
                              start + (end - start) * progress, "https://example.com"))
    return out


def market(sd: float, ornn: float, gpus=gr.GPUS) -> list[gr.Reading]:
    return [r for g in gpus for r in line("silicondata", g, 100, sd) + line("ornn", g, 100, ornn)]


def valid_notes(day: str = "2026-12-23") -> dict:
    notes = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    notes["analysis_date"] = day
    for row in notes["signals"] + notes["quotes"] + notes["forecasts"]:
        row.update(date=day, url="https://example.com/a")
    for row in notes["sources"]:
        row["url"] = "https://example.com/b"
    return copy.deepcopy(notes)


class ParseTests(unittest.TestCase):
    TABLE = ("<table><caption>H100 Neo-Cloud Index</caption><thead><tr><th>Date</th><th>Price</th></tr></thead>"
             '<tbody><tr><th scope="row">Dec 21, 2026</th><td>3.19</td></tr>'
             '<tr><th scope="row">Dec 22, 2026</th><td>3.20</td></tr></tbody></table>')

    def test_silicondata_uses_only_the_daily_table(self) -> None:
        rows = gr.parse_silicondata_page(self.TABLE + "<p>FAQ: currently $2.53</p>", "H100", "u")
        self.assertEqual([(r.day.isoformat(), r.price) for r in rows],
                         [("2026-12-21", 3.19), ("2026-12-22", 3.2)])

    def test_silicondata_rejects_ambiguous_missing_or_wrong_pages(self) -> None:
        for text, gpu in ((self.TABLE * 2, "H100"), ("<p>$3.20</p>", "H100"), (self.TABLE, "B200")):
            with self.subTest(gpu=gpu, size=len(text)), self.assertRaises(ValueError):
                gr.parse_silicondata_page(text, gpu, "u")

    def test_hyperscaler_row(self) -> None:
        text = ("<tr><th>GPU rental · hyperscaler</th><td>USD / GPU-hour</td><td>· as of <!-- -->Dec 22, 2026</td></tr>"
                "<tr><th><button>H100 Hyperscaler Index</button></th><td>—</td><td>$7.13</td></tr>")
        row = gr.parse_silicondata_hyperscaler(text, "u")
        self.assertEqual((row.day, row.price, row.tier), (END, 7.13, "hyperscaler"))

    def test_ornn_history_and_mismatched_gpu(self) -> None:
        payload = {"success": True, "gpu_type": "H100 SXM",
                   "data": [{"timestamp": "2026-12-22T05:00:00.000Z", "index_value": 2.79}]}
        self.assertEqual(gr.parse_ornn_history(payload, "H100", "u")[0].day, END)
        with self.assertRaises(ValueError):
            gr.parse_ornn_history(payload, "B200", "u")

    def test_implausible_price_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            gr.parse_silicondata_page(self.TABLE.replace("3.20", "3200"), "H100", "u")


class CacheTests(unittest.TestCase):
    def test_merge_keeps_old_history_and_counts_revisions(self) -> None:
        old = line("ornn", "H100", 3, 3, days=2)
        new = [old[-1]._replace(price=4.0), old[-1]._replace(day=END + timedelta(days=1))]
        merged, added, revised = gr.merge(old, new)
        self.assertEqual((len(merged), added, revised), (4, 1, 1))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a" / "series.csv"
            gr.save_cache(path, merged)
            self.assertEqual(sorted(gr.load_cache(path)), sorted(merged))
            self.assertEqual([p.name for p in path.parent.iterdir()], ["series.csv"])


class AnalysisTests(unittest.TestCase):
    def state(self, readings: list[gr.Reading]) -> dict:
        return gr.summarize(readings, END + timedelta(days=1))["state"]

    def test_market_states(self) -> None:
        for sd, ornn, expected in ((110, 112, "tight"), (90, 88, "loose"), (101, 100, "steady"),
                                   (110, 85, "split"), (90, 115, "split")):
            with self.subTest(sd=sd, ornn=ornn):
                self.assertEqual(self.state(market(sd, ornn))["code"], expected)

    def test_split_needs_two_conflicting_gpus(self) -> None:
        def build(conflicts: int) -> list[gr.Reading]:
            return [r for i, g in enumerate(gr.GPUS)
                    for r in market(110, 85 if i < conflicts else 112, (g,))]
        self.assertEqual(self.state(build(1))["code"], "tight")
        self.assertEqual(self.state(build(2))["code"], "split")

    def test_stalled_when_nothing_rose_this_week(self) -> None:
        rows = [r._replace(price=110.0) if r.day >= END - timedelta(days=10) else r
                for r in market(110, 112)]
        self.assertTrue(self.state(rows)["stalled"])
        self.assertFalse(self.state(market(110, 112))["stalled"])

    def test_too_little_history_gives_no_direction(self) -> None:
        rows = [r for r in market(110, 110) if r.day > END - timedelta(days=10)]
        summary = gr.summarize(rows, END)
        self.assertEqual(summary["state"]["code"], "unknown")
        self.assertIsNone(summary["gpus"][0]["month"])

    def test_change_refuses_a_distant_base(self) -> None:
        points = [(END - timedelta(days=14), 1.0), (END, 2.0)]
        self.assertIsNone(gr.change(points, 7))
        self.assertAlmostEqual(gr.change(points, 14), 100)

    def test_falls_back_to_ornn_when_silicondata_is_missing_or_stale(self) -> None:
        ornn = [r for g in gr.GPUS for r in line("ornn", g, 100, 90)]
        stale = [r for g in gr.GPUS for r in line("silicondata", g, 100, 110, last=END - timedelta(days=20))]
        for rows in (ornn, ornn + stale):
            summary = gr.summarize(rows, END)
            self.assertEqual((summary["primary"], summary["state"]["code"]), ("ornn", "loose"))

    def test_as_of_ignores_later_readings(self) -> None:
        summary = gr.summarize(market(110, 112), END - timedelta(days=5))
        self.assertEqual(summary["as_of"], (END - timedelta(days=5)).isoformat())

    def test_chart_ends_at_the_reported_change(self) -> None:
        for gpu in gr.summarize(market(110, 85), END)["gpus"]:
            self.assertAlmostEqual(gpu["indexed"]["silicondata"][-1][1], 100 + gpu["month"], places=1)
            self.assertAlmostEqual(gpu["indexed"]["ornn"][-1][1], 100 + gpu["check_month"], places=1)
            self.assertEqual(gpu["indexed"]["ornn"][0][1], 100)

    def test_year_comparison_reports_its_real_date(self) -> None:
        old = gr.Reading(date(2025, 11, 28), "silicondata", "H100", "neocloud", 55.0, "u")
        gpu = gr.summarize(market(110, 112) + [old], END)["gpus"][0]
        self.assertEqual(gpu["year"]["date"], "2025-11-28")
        self.assertAlmostEqual(gpu["year"]["change"], 100)


class NotesTests(unittest.TestCase):
    def test_filled_template_is_valid(self) -> None:
        self.assertEqual(rr.validate_notes(valid_notes()), [])

    def test_all_problems_are_listed_together(self) -> None:
        notes = valid_notes()
        notes["headline"] = "长" * 41
        notes["readings"][0]["target"] = "内存链相对 GPU 链"
        notes["signals"][0]["url"] = "javascript:alert(1)"
        notes["signals"][1]["date"] = "上周"
        notes["watch"].pop()
        notes["forecasts"][0]["source"] = ""
        self.assertEqual(len(rr.validate_notes(notes)), 6)

    def test_only_plain_dates_are_accepted(self) -> None:
        for bad in ("20261223", "2026-W52-3", 20261223, None, "2026-02-30", "2026-12-23 "):
            with self.subTest(bad=bad):
                notes = valid_notes()
                notes["signals"][0]["date"] = bad
                self.assertEqual(len(rr.validate_notes(notes)), 1)

    def test_malformed_rows_do_not_crash(self) -> None:
        notes = valid_notes()
        notes.update(points="x", signals=["y", "z"], quotes=[{}], missing="none", readings=[{}], forecasts=[{}])
        self.assertTrue(rr.validate_notes(notes))


class RenderTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cache = self.root / "series.csv"
        gr.save_cache(self.cache, market(110, 85))

    def run_render(self, notes: dict) -> tuple[int, str]:
        path = self.root / "notes.json"
        path.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = rr.main(["--notes", str(path), "--cache", str(self.cache), "--out-dir", str(self.root / "out")])
        return code, err.getvalue()

    def read(self, name: str) -> str:
        return (self.root / "out" / name).read_text(encoding="utf-8")

    def test_writes_matched_set_without_overwriting(self) -> None:
        self.assertEqual(self.run_render(valid_notes())[0], 0)
        (self.root / "out" / "monitor-gpu-rental-2026-12-23.md").unlink()
        self.assertEqual(self.run_render(valid_notes())[0], 0)
        names = {p.name for p in (self.root / "out").iterdir()}
        self.assertTrue({f"monitor-gpu-rental-2026-12-23(1).{e}" for e in ("md", "html", "json")} <= names)
        self.assertIn('href="monitor-gpu-rental-2026-12-23%281%29.md"', self.read("monitor-gpu-rental-2026-12-23(1).html"))

    def test_page_is_self_contained_and_escapes_notes(self) -> None:
        notes = valid_notes()
        notes["headline"] = "<script>alert(1)</script>"
        self.run_render(notes)
        page = self.read("monitor-gpu-rental-2026-12-23.html")
        self.assertNotIn("<script>alert", page)
        self.assertIn("信号打架", page)
        self.assertIsNone(re.search(r'(?:src|<link[^>]*href)="?https?:', page))
        self.assertNotIn("output/", page)
        data = re.search(r'id="data">(.*?)</script>', page)[1]
        self.assertEqual([c["title"] for c in json.loads(data)], ["Silicon Data", "Ornn"])

    def test_readings_are_computed_and_compared_with_the_latest_earlier_snapshot(self) -> None:
        gr.save_cache(self.cache, market(100, 100))
        self.run_render(valid_notes("2026-12-22"))
        # Snapshots written before the readings block existed still hold the summary it needs.
        old = self.root / "out" / "monitor-gpu-rental-2026-12-22.json"
        data = json.loads(old.read_text(encoding="utf-8"))
        del data["readings"], data["notes"]["readings"]
        old.write_text(json.dumps(data), encoding="utf-8")
        h200_only = line("silicondata", "H200", 100, 121)
        gr.save_cache(self.cache, market(110, 85, ("H100", "B200", "B300")) + h200_only)
        self.assertEqual(self.run_render(valid_notes("2026-12-23"))[0], 0)
        snapshot = json.loads(self.read("monitor-gpu-rental-2026-12-23.json"))
        self.assertEqual(snapshot["compared_with"], "2026-12-22")
        h100, _, premium = snapshot["readings"]
        self.assertEqual((h100["value"], h100["month"], h100["label"], h100["change"], h100["rule"]),
                         ("$110.00", "+10.0%", "四周上涨", "上期为四周横盘", "四周涨幅低于 3%，改为横盘"))
        self.assertEqual((premium["value"], premium["month"], premium["trend"]), ("比 H100 贵 10%", "+10.0 个百分点", "up"))

    def test_forecasts_show_their_source_and_date(self) -> None:
        self.run_render(valid_notes())
        for name in ("monitor-gpu-rental-2026-12-23.md", "monitor-gpu-rental-2026-12-23.html"):
            text = self.read(name)
            self.assertIn("第三方预测", text)
            self.assertIn("发布预测的机构", text)
            self.assertEqual(find_banned(text), [])

    def test_market_views_are_refused(self) -> None:
        notes = valid_notes()
        notes["readings"][0]["fact"] = "继续看涨"
        code, err = self.run_render(notes)
        self.assertEqual(code, 1)
        self.assertIn("看涨", err)
        self.assertFalse((self.root / "out").exists())

    def test_stale_data_is_flagged(self) -> None:
        self.run_render(valid_notes("2026-12-30"))
        self.assertIn("结论可能已过时", self.read("monitor-gpu-rental-2026-12-30.html"))

    def test_bad_notes_or_empty_cache_write_nothing(self) -> None:
        code, err = self.run_render({**valid_notes(), "watch": []})
        self.assertEqual(code, 1)
        self.assertIn("watch", err)
        self.assertEqual(self.run_render(valid_notes("2020-01-01"))[0], 1)
        self.assertFalse((self.root / "out").exists())


if __name__ == "__main__":
    unittest.main()

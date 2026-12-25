import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_regime as br  # noqa: E402
from report_wording import WordingError, find_banned  # noqa: E402


def _make_cycles_json(
    kind: str,
    stage: str,
    *,
    latest_date: str = "2026-12-18",
    latest_close: float = 100.0,
    start_date: str = "2026-11-20",
    start_close: float = 80.0,
    extreme_date: str = "2026-12-15",
    extreme_close: float = 105.0,
    reverse_line: float = 84.0,
    void_line: float | None = None,
    settle_line: float | None = None,
    settle_date: str | None = None,
) -> dict:
    return {
        "params": {"threshold": 0.2, "guard_days": 180},
        "cycles": [],
        "voided_rallies": [],
        "current": {
            "kind": kind,
            "stage": stage,
            "start_date": start_date,
            "start_close": start_close,
            "extreme_date": extreme_date,
            "extreme_close": extreme_close,
            "latest_date": latest_date,
            "latest_close": latest_close,
            "reverse_line": reverse_line,
            "void_line": void_line,
            "settle_line": settle_line,
            "settle_date": settle_date,
        },
    }


def _write_close_csv(path: Path, rows: list[tuple[str, float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["date,close", *[f"{d},{c}" for d, c in rows]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_pe_csv(path: Path, rows: list[tuple[str, float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["date,pe", *[f"{d},{v}" for d, v in rows]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_nhnl_report(
    path: Path,
    *,
    code: str = "SOX",
    analysis_date: str = "2026-12-18",
    data_date: str = "2026-12-18",
    verdict_heading: str = "P0 — 宽度转熊预警",
    universe: int = 30,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""# {code} NH-NL 宽度状态监控（{analysis_date}）

- 分析日期：{analysis_date}；行情数据截至：{data_date}
- 样本：{universe} 只成分（当日可判 {universe} 只）

## 〇、一分钟白话速读

1. **当前宽度读数需要关注。** 详情见下文。

## 一、状态判定：{verdict_heading}

判定理由：

- 测试样本。

## 五、两侧触发器（挂预警）

- **恶化路径**：前哨股跌破 52 周低点。
- **修复路径**：周比率回到 +0.357 以上。
""",
        encoding="utf-8",
    )


def _write_breadth_csv(path: Path, weekly_states: list[tuple[str, float, int, int]]) -> None:
    """Write a synthetic daily breadth CSV where each (friday_str, ratio, nh, nl) fills 5 business days."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for fri_str, ratio, nh, nl in weekly_states:
        fri = pd.Timestamp(fri_str)
        days = pd.bdate_range(end=fri, periods=5)
        for day in days:
            rows.append({
                "date": day.strftime("%Y-%m-%d"),
                "nh": nh,
                "nl": nl,
                "daily_nhnl": nh - nl,
                "weekly_nhnl": (nh - nl) * 5,
                "weekly_ratio": ratio,
                "n_eligible": 30,
                "index_close": 100.0,
            })
    pd.DataFrame(rows).to_csv(path, index=False)


class RegistryScopeTests(unittest.TestCase):
    def test_broad_base_ndx_has_no_scope_warnings(self) -> None:
        entry = br.resolve_index("NDX")
        self.assertEqual(entry["code"], "NDX")
        self.assertEqual(entry["scope_warnings"], [])

    def test_aliases_map_to_canonical_codes(self) -> None:
        self.assertEqual(br.resolve_index("STAR50")["code"], "000688")
        self.assertEqual(br.resolve_index("star50")["code"], "000688")
        self.assertEqual(br.resolve_index("000688.SH")["code"], "000688")
        self.assertEqual(br.resolve_index("纳指")["code"], "NDX")
        self.assertEqual(br.resolve_index("^SOX")["code"], "SOX")
        self.assertEqual(br.resolve_index("399006")["code"], "399006")
        self.assertEqual(br.resolve_index("创业板指")["code"], "399006")
        self.assertEqual(br.resolve_index("HSTECH")["code"], "HSTECH")
        self.assertEqual(br.resolve_index("恒生科技")["code"], "HSTECH")
        self.assertEqual(br.resolve_index("道指")["code"], "DJI")
        self.assertEqual(br.resolve_index("^DJI")["code"], "DJI")
        self.assertEqual(br.resolve_index("沪深300")["code"], "000300")
        self.assertEqual(br.resolve_index("CSI300")["code"], "000300")
        self.assertEqual(br.resolve_index("恒指")["code"], "HSI")
        self.assertEqual(br.resolve_index("^HSI")["code"], "HSI")
        self.assertEqual(br.resolve_index("日经225")["code"], "N225")
        self.assertEqual(br.resolve_index("^N225")["code"], "N225")

    def test_market_field_overrides_caret_symbol_heuristic(self) -> None:
        self.assertFalse(br.is_us_market_index({"code": "HSTECH", "market": "HK", "yahoo_symbol": "^HSTECH"}))
        self.assertFalse(br.is_us_market_index(br.resolve_index("HSTECH")))
        self.assertFalse(br.is_us_market_index(br.resolve_index("399006")))
        self.assertFalse(br.is_us_market_index(br.resolve_index("000300")))
        self.assertFalse(br.is_us_market_index(br.resolve_index("HSI")))
        self.assertFalse(br.is_us_market_index(br.resolve_index("N225")))
        self.assertTrue(br.is_us_market_index(br.resolve_index("NDX")))
        self.assertTrue(br.is_us_market_index(br.resolve_index("SPX")))
        self.assertTrue(br.is_us_market_index(br.resolve_index("DJI")))

    def test_sector_and_industry_add_scope_and_small_sample_warnings(self) -> None:
        sox = br.resolve_index("SOX")
        self.assertIn("只代表半导体行业，不代表大盘", sox["scope_warnings"])
        self.assertIn("宽度样本小，单只股票影响大", sox["scope_warnings"])

        star = br.resolve_index("000688")
        self.assertIn("只代表科创板核心科技板块，不代表A股全市场", star["scope_warnings"])
        self.assertIn("宽度样本小，单只股票影响大", star["scope_warnings"])

    def test_small_sample_warning_applies_regardless_of_type(self) -> None:
        custom_registry = {
            "indices": [
                {
                    "code": "MINI50",
                    "aliases": [],
                    "name": "测试宽基50",
                    "type": "宽基",
                    "nominal_constituents": 50,
                    "scope_note": "",
                    "cyclical_earnings": False,
                    "nhnl_preset": None,
                    "valuation_code": "MINI50",
                }
            ],
            "etf_redirects": {},
            "known_stocks": [],
        }
        entry = br.resolve_index("MINI50", custom_registry)
        self.assertEqual(entry["scope_warnings"], ["宽度样本小，单只股票影响大"])

    def test_under_20_constituents_raises_scope_error(self) -> None:
        custom_registry = {
            "indices": [
                {
                    "code": "TINY10",
                    "aliases": [],
                    "name": "迷你篮子",
                    "type": "行业",
                    "nominal_constituents": 10,
                    "scope_note": "太小",
                    "cyclical_earnings": False,
                    "nhnl_preset": None,
                    "valuation_code": "TINY10",
                }
            ],
            "etf_redirects": {},
            "known_stocks": [],
        }
        with self.assertRaises(br.ScopeError) as ctx:
            br.resolve_index("TINY10", custom_registry)
        self.assertIn("20", str(ctx.exception))

    def test_etf_redirects_to_index(self) -> None:
        for etf, target in (
            ("SOXX", "SOX"), ("qqq", "NDX"), ("SPY", "SPX"), ("DIA", "DJI"),
            ("588000", "000688"), ("510300", "000300"), ("2800.HK", "HSI"), ("1321.T", "N225"),
        ):
            with self.subTest(etf=etf):
                with self.assertRaises(br.ScopeError) as ctx:
                    br.resolve_index(etf)
                self.assertIn("ETF", str(ctx.exception))
                self.assertIn(target, str(ctx.exception))

    def test_stocks_raise_with_research_redirect(self) -> None:
        for ticker in ("NVDA", "AAPL", "BRK.B", "600519", "SMCI"):
            with self.subTest(ticker=ticker):
                with self.assertRaises(br.ScopeError) as ctx:
                    br.resolve_index(ticker)
                self.assertIn("research-*", str(ctx.exception))
                self.assertIn("chain-alpha-position-plan", str(ctx.exception))

    def test_etf_redirects_include_soxl_and_guide_unregistered_properly(self) -> None:
        with self.assertRaises(br.ScopeError) as ctx:
            br.resolve_index("SOXL")
        self.assertIn("ETF", str(ctx.exception))
        self.assertIn("SOX", str(ctx.exception))

        with self.assertRaises(br.ScopeError) as ctx:
            br.resolve_index("FOOXYZ")
        msg = str(ctx.exception)
        self.assertIn("research-*", msg)
        self.assertIn("ETF", msg)
        self.assertIn("index-registry.json", msg)

    def test_unregistered_code_raises(self) -> None:
        with self.assertRaises(br.ScopeError) as ctx:
            br.resolve_index("UNKNOWN_IDX")
        self.assertIn("未登记", str(ctx.exception))

    def test_cli_exits_nonzero_on_scope_error(self) -> None:
        self.assertEqual(br.main(["--code", "SOXX"]), 1)


class ConflictMatrix27Tests(unittest.TestCase):
    EXPECTED = {
        ("bull", "P5"): ("一致", None, None),
        ("bull", "P6"): ("一致", None, None),
        ("bull", "NEUTRAL"): ("无信号", None, None),
        ("bull", "P2"): ("无信号", None, None),
        ("bull", "P3"): ("无信号", None, None),
        ("bull", "P4"): ("无信号", None, None),
        ("bull", "PX"): ("提示", "内部转弱", "熊市确认线"),
        ("bull", "P0"): ("提示", "内部转弱", "熊市确认线"),
        ("bull", "P1"): ("提示", "内部转弱", "熊市确认线"),
        ("pending", "P5"): ("一致", "宽度支持", "转牛线 / 转牛观察日"),
        ("pending", "P2"): ("无信号", None, None),
        ("pending", "P3"): ("无信号", None, None),
        ("pending", "P4"): ("无信号", None, None),
        ("pending", "P6"): ("提示", "未获宽度支持", "作废线、转牛线"),
        ("pending", "NEUTRAL"): ("提示", "未获宽度支持", "作废线、转牛线"),
        ("pending", "PX"): ("提示", "未获宽度支持", "作废线、转牛线"),
        ("pending", "P0"): ("提示", "未获宽度支持", "作废线、转牛线"),
        ("pending", "P1"): ("提示", "强冲突：再次投降", "作废线"),
        ("bear", "P0"): ("一致", None, None),
        ("bear", "P6"): ("无信号", None, None),
        ("bear", "NEUTRAL"): ("无信号", None, None),
        ("bear", "PX"): ("无信号", None, None),
        ("bear", "P1"): ("提示", "底部观察区", "牛市确认线"),
        ("bear", "P2"): ("提示", "底部观察区", "牛市确认线"),
        ("bear", "P3"): ("提示", "可能转折", "牛市确认线"),
        ("bear", "P4"): ("提示", "可能转折", "牛市确认线"),
        ("bear", "P5"): ("提示", "可能转折", "牛市确认线"),
    }

    def test_all_27_combinations_defined_and_exact(self) -> None:
        self.assertEqual(len(br.CONFLICT_MATRIX), 27)
        self.assertEqual(len(self.EXPECTED), 27)
        for cycle_state in ("bull", "pending", "bear"):
            for nhnl_state in br.NHNL_STATES:
                with self.subTest(cycle=cycle_state, nhnl=nhnl_state):
                    raw = br.resolve_raw_cell(
                        cycle_state,
                        nhnl_state,
                        p1_reappeared=True,
                        anchor_date=date(2026, 1, 1),
                        p5_trigger_date=date(2026, 1, 10),
                    )
                    self.assertEqual(
                        (raw["relation"], raw["prompt"], raw["decision_line"]),
                        self.EXPECTED[(cycle_state, nhnl_state)],
                    )


class RuleDetailTests(unittest.TestCase):
    def test_two_week_confirmation_and_watch(self) -> None:
        one_week = br.evaluate_regime("bull", "PX", cycle_leg_start="2026-01-01", prior_weeks=[])
        self.assertEqual(one_week["status"], "watch")
        self.assertEqual(one_week["prompt"], "内部转弱（待观察）")
        self.assertEqual(one_week["streak_weeks"], 1)
        self.assertEqual(one_week["decision_line"], "熊市确认线")

        two_weeks_mixed = br.evaluate_regime(
            "bull",
            "P0",
            cycle_leg_start="2026-01-01",
            prior_weeks=[{"cycle_state": "bull", "cycle_leg_start": "2026-01-01", "nhnl_state": "PX"}],
        )
        self.assertEqual(two_weeks_mixed["status"], "active")
        self.assertEqual(two_weeks_mixed["prompt"], "内部转弱")
        self.assertEqual(two_weeks_mixed["streak_weeks"], 2)

        bear_p3_watch = br.evaluate_regime("bear", "P3", cycle_leg_start="2026-01-01", prior_weeks=[])
        self.assertEqual(bear_p3_watch["status"], "watch")
        self.assertTrue(bear_p3_watch["unverified"])
        self.assertIn("未验证", bear_p3_watch["unverified_note"])

    def test_p1_fires_immediately_without_two_week_wait(self) -> None:
        bull_p1 = br.evaluate_regime("bull", "P1", prior_weeks=[], week_in_progress=True)
        self.assertEqual(bull_p1["status"], "active")
        self.assertEqual(bull_p1["prompt"], "内部转弱")

        pending_p1 = br.evaluate_regime("pending", "P1", p1_reappeared=True, prior_weeks=[])
        self.assertEqual(pending_p1["status"], "active")
        self.assertEqual(pending_p1["prompt"], "强冲突：再次投降")

    def test_cycle_direction_change_resets_counter(self) -> None:
        res = br.evaluate_regime(
            "bull",
            "P0",
            cycle_leg_start="2026-06-01",
            prior_weeks=[{"cycle_state": "bear", "cycle_leg_start": "2026-03-01", "nhnl_state": "P0"}],
        )
        self.assertEqual(res["status"], "watch")
        self.assertEqual(res["streak_weeks"], 1)

        leg_change = br.evaluate_regime(
            "bull",
            "P0",
            cycle_leg_start="2026-06-01",
            prior_weeks=[{"cycle_state": "bull", "cycle_leg_start": "2025-01-01", "nhnl_state": "P0"}],
        )
        self.assertEqual(leg_change["status"], "watch")
        self.assertEqual(leg_change["streak_weeks"], 1)

    def test_p5_residual_filter_in_bear_and_pending(self) -> None:
        residual_bear = br.evaluate_regime(
            "bear",
            "P5",
            anchor_date=date(2026, 7, 17),
            p5_trigger_date=date(2026, 7, 10),
        )
        self.assertEqual(residual_bear["status"], "none")
        self.assertEqual(residual_bear["filtered_reason"], "residual_p5")
        self.assertIsNone(residual_bear["prompt"])

        fresh_bear = br.evaluate_regime(
            "bear",
            "P5",
            anchor_date=date(2026, 7, 17),
            p5_trigger_date=date(2026, 7, 24),
            prior_weeks=[
                {
                    "cycle_state": "bear",
                    "nhnl_state": "P5",
                    "anchor_date": date(2026, 7, 17),
                    "p5_trigger_date": date(2026, 7, 24),
                }
            ],
        )
        self.assertEqual(fresh_bear["status"], "active")
        self.assertEqual(fresh_bear["prompt"], "可能转折")

        residual_pending = br.evaluate_regime(
            "pending",
            "P5",
            anchor_date=date(2026, 11, 20),
            p5_trigger_date=date(2026, 11, 20),
        )
        self.assertEqual(residual_pending["status"], "none")
        self.assertEqual(residual_pending["filtered_reason"], "residual_p5")

    def test_pending_reappeared_p1_vs_continuing_p1(self) -> None:
        continuing = br.evaluate_regime("pending", "P1", p1_reappeared=False)
        self.assertEqual(continuing["status"], "none")
        self.assertEqual(continuing["filtered_reason"], "continuing_p1")

        reappeared = br.evaluate_regime("pending", "P1", p1_reappeared=True)
        self.assertEqual(reappeared["status"], "active")
        self.assertEqual(reappeared["prompt"], "强冲突：再次投降")

    def test_in_progress_week_does_not_count_toward_two_week_confirm(self) -> None:
        stay_watch = br.evaluate_regime(
            "bull",
            "PX",
            cycle_leg_start="2026-01-01",
            prior_weeks=[{"cycle_state": "bull", "cycle_leg_start": "2026-01-01", "nhnl_state": "PX"}],
            week_in_progress=True,
        )
        self.assertEqual(stay_watch["status"], "watch")
        self.assertEqual(stay_watch["streak_weeks"], 1)
        self.assertIn("未走完", stay_watch["week_in_progress_note"])

        already_two = br.evaluate_regime(
            "bull",
            "PX",
            cycle_leg_start="2026-01-01",
            prior_weeks=[
                {"cycle_state": "bull", "cycle_leg_start": "2026-01-01", "nhnl_state": "PX"},
                {"cycle_state": "bull", "cycle_leg_start": "2026-01-01", "nhnl_state": "P0"},
            ],
            week_in_progress=True,
        )
        self.assertEqual(already_two["status"], "active")
        self.assertEqual(already_two["streak_weeks"], 2)

    def test_conditional_rules_require_evidence(self) -> None:
        missing_p1 = br.evaluate_regime("pending", "P1", p1_reappeared=None)
        self.assertEqual(missing_p1["status"], "none")
        self.assertEqual(missing_p1["filtered_reason"], "missing_p1_history")
        self.assertIsNone(missing_p1["prompt"])

        missing_p5_bear = br.evaluate_regime("bear", "P5", anchor_date=date(2026, 7, 17), p5_trigger_date=None)
        self.assertEqual(missing_p5_bear["status"], "none")
        self.assertEqual(missing_p5_bear["filtered_reason"], "missing_p5_evidence")

        missing_p5_pending = br.evaluate_regime("pending", "P5", anchor_date=date(2026, 11, 20), p5_trigger_date=None)
        self.assertEqual(missing_p5_pending["status"], "none")
        self.assertEqual(missing_p5_pending["filtered_reason"], "missing_p5_evidence")


class IntegrationSnapshotTests(unittest.TestCase):
    def _setup_workspace(self, root: Path) -> tuple[Path, Path]:
        cache_root = root / "cache" / "market-data"
        monitor_dir = root / "monitor"
        (cache_root / "index-cycle").mkdir(parents=True)
        (cache_root / "nhnl").mkdir(parents=True)
        (cache_root / "index-valuation").mkdir(parents=True)
        monitor_dir.mkdir(parents=True)
        return cache_root, monitor_dir

    def _populate_pe_series(self, path: Path, end_date: str = "2026-12-18", end_pe: float = 35.0) -> None:
        dates = pd.date_range("2016-01-01", end_date, freq="W-FRI")
        rows = [(d.strftime("%Y-%m-%d"), round(15.0 + (i % 30), 2)) for i, d in enumerate(dates[:-1])]
        rows.append((end_date, end_pe))
        _write_pe_csv(path, rows)

    def test_title_matches_cycle_json_regardless_of_breadth_or_valuation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            for kind, stage, expected_label in (
                ("bull", "confirmed", "牛市"),
                ("bull", "pending", "反弹（牛市待确认）"),
                ("bear", "confirmed", "熊市"),
            ):
                with self.subTest(expected=expected_label):
                    cj = _make_cycles_json(
                        kind, stage,
                        void_line=8408.59 if stage == "pending" else None,
                        settle_line=14634.72 if stage == "pending" else None,
                        settle_date="2027-05-19" if stage == "pending" else None,
                    )
                    (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
                    _write_close_csv(cache_root / "index-cycle" / "SOX-close.csv", [("2026-12-11", 98.0), ("2026-12-18", 100.0)])
                    _write_nhnl_report(monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md", verdict_heading="P1 — 宽度投降")
                    self._populate_pe_series(cache_root / "index-valuation" / "SOX-pe.csv", end_pe=99.0)
                    snap = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
                    self.assertIn(f"周期判断：{expected_label}（2026-12-18）", snap["title"])
                    self.assertEqual(snap["regime"]["cycle_label"], expected_label)

    def test_missing_breadth_runs_cleanly_without_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed")
            (cache_root / "index-cycle" / "SPX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "SPX-close.csv", [("2026-12-11", 99.0), ("2026-12-18", 100.0)])
            snap = br.build_snapshot("SPX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            md = br.render_markdown(snap)
            self.assertEqual(snap["nhnl"]["freshness"], "无数据")
            self.assertFalse(snap["regime"]["conflict_evaluated"])
            self.assertIn("无数据", md)
            self.assertIn("没有预警不等于安全", md)

    def test_stale_cross_week_nhnl_skips_conflict_and_stale_valuation_still_displays(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-11-27", 95.0), ("2026-12-18", 100.0)])
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-NDX-2026-12-11.md",
                code="NDX", analysis_date="2026-12-11", data_date="2026-12-11", verdict_heading="P0 — 宽度转熊预警", universe=101,
            )
            self._populate_pe_series(cache_root / "index-valuation" / "NDX-pe.csv", end_date="2026-11-27", end_pe=30.0)

            snap = br.build_snapshot(
                "NDX",
                cache_root=cache_root,
                monitor_dir=monitor_dir,
                analysis_date=date(2026, 12, 22),
                latest_trading_day=date(2026, 12, 21),
            )
            md = br.render_markdown(snap)
            self.assertEqual(snap["cycle"]["freshness"], "过期")
            self.assertEqual(snap["nhnl"]["freshness"], "过期")
            self.assertFalse(snap["regime"]["conflict_evaluated"])
            self.assertIsNone(snap["regime"]["prompt"])
            self.assertEqual(snap["valuation"]["freshness"], "过期")
            self.assertIn("30.0x", md)
            self.assertIn("不判冲突", md)

    def test_script_vs_review_override_lists_both_and_uses_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json(
                "bull", "pending",
                latest_date="2026-12-18", latest_close=10194.41,
                void_line=8408.59, settle_line=14634.72, settle_date="2027-05-19",
                reverse_line=9000.0,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "SOX-close.csv", [("2026-12-11", 10000.0), ("2026-12-18", 10194.41)])
            (monitor_dir / "monitor-index-cycle-bull-SOX-2026-12-18.md").write_text(
                """# SOX 历史牛市周期

> **分析日期：2026-12-18；行情数据截至：2026-12-18。**

<!-- cycle-table:start -->
| 序号 | 起始日 | 终止日/当前最高日 | 持续天数 | 幅度 | 主要原因 |
|---|---|---|---|---|---|
| 本轮反弹 | 2026-11-20 | 2026-12-15 | 25 | +31.3% | 反弹 |
<!-- cycle-table:end -->

## 当前反弹：能否升级为牛市

| 线 | 数值 |
|---|---|
| 作废线 | 8,408.59 |

升级为新牛市约 70%（旧写法）。所在格：估值已重置。
""",
                encoding="utf-8",
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX",
                verdict_heading="P6（名义）— 实质为 P0 宽度转熊预警",
            )
            self._populate_pe_series(cache_root / "index-valuation" / "SOX-pe.csv", end_date="2026-12-18", end_pe=35.0)
            snap = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            ndx_cj = _make_cycles_json("bull", "confirmed", latest_date="2026-12-18", latest_close=20000.0, reverse_line=16000.0)
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(ndx_cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-12-11", 19800.0), ("2026-12-18", 20000.0)])
            _write_nhnl_report(monitor_dir / "monitor-nhnl-bottom-NDX-2026-12-18.md", code="NDX", verdict_heading="NEUTRAL — 宽度中性", universe=101)
            ndx_snap = br.build_snapshot("NDX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))

            md = br.render_markdown(snap, comparisons=[ndx_snap])
            self.assertTrue(snap["nhnl"]["override_mismatch"])
            self.assertEqual(snap["nhnl"]["script_state"], "P6")
            self.assertEqual(snap["nhnl"]["reviewed_state"], "P0")
            self.assertTrue(snap["nhnl"]["script_same_conclusion"])
            self.assertEqual(snap["regime"]["prompt"], "未获宽度支持")
            self.assertIn("两种状态结论相同", md)
            self.assertNotIn("70%", md)  # prose of the cycle report is never quoted
            self.assertIn("**历史同类情形：样本不足。**", md)
            self.assertIn("| 当前状态 | 反弹，牛市待确认；未获宽度支持 |", md)
            self.assertLess(md.index("不是买卖点"), md.index("## 核心结论"))
            self.assertEqual(find_banned(md), [])
            self.assertIn("假设盈利不变", md)
            self.assertIn("盈利周期股提示", md)
            self.assertIn("转牛观察日：`2027-05-19`", md)
            self.assertIn("NH-NL 非点位触发条件", md)
            self.assertNotIn("置信度", md.replace("不输出置信度打分", ""))
            # Ladder sorted strictly descending.
            levels = [row["level"] for row in snap["ladder"]]
            self.assertEqual(levels, sorted(levels, reverse=True))
            # Mandatory sections present.
            for heading in (
                "## 适用范围",
                "## 核心结论",
                "## 一分钟白话速读",
                "## 阶段卡",
                "## 三维读数卡",
                "## 冲突解读",
                "## 关键价位梯子",
                "## 下次复查条件",
                "## 多指数对照",
                "## 免责声明",
            ):
                self.assertIn(heading, md)

    def test_prev_week_reviewed_report_used_for_two_week_confirm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", start_date="2025-01-01", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [("2025-01-01", 60.0), ("2026-12-04", 95.0), ("2026-12-11", 98.0), ("2026-12-18", 100.0)],
            )
            # Breadth CSV looks NEUTRAL both weeks, but human reviews override both weeks to P0.
            _write_breadth_csv(
                cache_root / "nhnl" / "nhnl_daily_SOX.csv",
                [
                    ("2026-10-09", 0.1, 2, 1),
                    ("2026-10-16", 0.1, 2, 1),
                    ("2026-10-23", 0.1, 2, 1),
                    ("2026-10-30", 0.1, 2, 1),
                    ("2026-11-06", 0.1, 2, 1),
                    ("2026-11-13", 0.1, 2, 1),
                    ("2026-11-20", 0.1, 2, 1),
                    ("2026-11-27", 0.1, 2, 1),
                    ("2026-12-04", 0.1, 2, 1),
                    ("2026-12-11", 0.1, 2, 1),
                    ("2026-12-18", 0.1, 2, 1),
                ],
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-11.md",
                code="SOX", analysis_date="2026-12-11", data_date="2026-12-11",
                verdict_heading="NEUTRAL（名义）— 实质为 P0 宽度转熊预警",
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX", analysis_date="2026-12-18", data_date="2026-12-18",
                verdict_heading="NEUTRAL（名义）— 实质为 P0 宽度转熊预警",
            )
            snap = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap["regime"]["status"], "active")
            self.assertEqual(snap["regime"]["prompt"], "内部转弱")
            self.assertEqual(snap["regime"]["streak_weeks"], 2)

    def test_write_appends_numeric_suffix_without_overwriting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root, monitor_dir = self._setup_workspace(root)
            cj = _make_cycles_json("bull", "confirmed", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-12-11", 99.0), ("2026-12-18", 100.0)])

            _, first = br.run(["--code", "NDX", "--cache-root", str(cache_root), "--monitor-dir", str(monitor_dir), "--analysis-date", "2026-12-18", "--write"])
            _, second = br.run(["--code", "NDX", "--cache-root", str(cache_root), "--monitor-dir", str(monitor_dir), "--analysis-date", "2026-12-18", "--write"])
            self.assertEqual(first.name, "monitor-market-regime-NDX-2026-12-18.md")
            self.assertEqual(second.name, "monitor-market-regime-NDX-2026-12-18(1).md")
            self.assertTrue(first.exists() and second.exists())

    def test_valuation_does_not_alter_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-12-11", 99.0), ("2026-12-18", 100.0)])
            _write_nhnl_report(monitor_dir / "monitor-nhnl-bottom-NDX-2026-12-18.md", code="NDX", verdict_heading="P5 — 宽度牛市确认", universe=101)

            self._populate_pe_series(cache_root / "index-valuation" / "NDX-pe.csv", end_pe=10.0)
            low_snap = br.build_snapshot("NDX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self._populate_pe_series(cache_root / "index-valuation" / "NDX-pe.csv", end_pe=99.0)
            high_snap = br.build_snapshot("NDX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))

            self.assertEqual(low_snap["regime"], high_snap["regime"])
            self.assertIsNone(low_snap["valuation"]["cyclical_note"])

    def test_monday_reports_align_by_data_date_for_two_week_confirm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", start_date="2025-01-01", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [("2025-01-01", 60.0), ("2026-12-04", 95.0), ("2026-12-11", 98.0), ("2026-12-18", 100.0)],
            )
            # Case A: consecutive Friday data (12-11 and 12-18) saved with Monday filenames (12-14 and 12-21).
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-14.md",
                code="SOX", analysis_date="2026-12-14", data_date="2026-12-11",
                verdict_heading="NEUTRAL（名义）— 实质为 P0 宽度转熊预警",
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-21.md",
                code="SOX", analysis_date="2026-12-21", data_date="2026-12-18",
                verdict_heading="NEUTRAL（名义）— 实质为 P0 宽度转熊预警",
            )
            snap_active = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 21))
            self.assertEqual(snap_active["regime"]["status"], "active")
            self.assertEqual(snap_active["regime"]["streak_weeks"], 2)

            # Case B: P0 (12-04) -> NEUTRAL (12-11, Monday filename 12-14) -> P0 (12-18, Monday filename 12-21) must stay watch.
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-07.md",
                code="SOX", analysis_date="2026-12-07", data_date="2026-12-04",
                verdict_heading="P0 — 宽度转熊预警",
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-14.md",
                code="SOX", analysis_date="2026-12-14", data_date="2026-12-11",
                verdict_heading="NEUTRAL — 宽度中性",
            )
            snap_watch = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 21))
            self.assertEqual(snap_watch["regime"]["status"], "watch")
            self.assertEqual(snap_watch["regime"]["streak_weeks"], 1)

    def test_report_only_without_csv_does_not_activate_unproven_p1_or_p5(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json(
                "bull", "pending", start_date="2026-11-20", latest_date="2026-12-18",
                void_line=8408.59, settle_line=14634.72, settle_date="2027-05-19", reverse_line=8155.53,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [("2026-06-22", 14634.72), ("2026-11-20", 8408.59), ("2026-12-11", 10150.0), ("2026-12-18", 10194.41)],
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX", analysis_date="2026-12-18", data_date="2026-12-18",
                verdict_heading="P1 — 宽度投降",
            )
            snap_no_hist = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_no_hist["regime"]["status"], "none")
            self.assertEqual(snap_no_hist["regime"]["filtered_reason"], "missing_p1_history")
            # Minor #2: reverse_line < void_line must state 作废先触发.
            md = br.render_markdown(snap_no_hist)
            self.assertIn("作废先触发", md)

            # Adding an earlier non-P1 report inside the same pending leg proves P1 reappeared.
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-11.md",
                code="SOX", analysis_date="2026-12-11", data_date="2026-12-11",
                verdict_heading="P2 — 宽度生还",
            )
            snap_reappeared = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_reappeared["regime"]["status"], "active")
            self.assertEqual(snap_reappeared["regime"]["prompt"], "强冲突：再次投降")

            # Report-only bear x P5 without trigger date must not activate.
            bear_cj = _make_cycles_json(
                "bear", "confirmed", start_date="2026-06-22", extreme_date="2026-11-20",
                latest_date="2026-12-18", reverse_line=10090.0,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(bear_cj), encoding="utf-8")
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX", analysis_date="2026-12-18", data_date="2026-12-18",
                verdict_heading="P5 — 宽度牛市确认",
            )
            snap_p5 = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_p5["regime"]["status"], "none")
            self.assertEqual(snap_p5["regime"]["filtered_reason"], "missing_p5_evidence")

    def test_fresh_csv_overrides_older_report_and_half_week_stays_in_progress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", start_date="2025-01-01", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [("2025-01-01", 60.0), ("2026-12-11", 98.0), ("2026-12-18", 100.0)],
            )
            # Stale previous-week report must NOT mask fresh same-week P1 CSV.
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-11.md",
                code="SOX", analysis_date="2026-12-11", data_date="2026-12-11",
                verdict_heading="P6 — 宽度回调",
            )
            weeks = [(d.strftime("%Y-%m-%d"), 0.0, 1, 1) for d in pd.date_range("2026-10-09", "2026-12-11", freq="W-FRI")]
            weeks.append(("2026-12-18", -0.8, 0, 15))
            _write_breadth_csv(cache_root / "nhnl" / "nhnl_daily_SOX.csv", weeks)
            snap_csv = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 19))
            self.assertEqual(snap_csv["nhnl"]["freshness"], "最新")
            self.assertEqual(snap_csv["nhnl"]["reviewed_state"], "P1")
            self.assertEqual(snap_csv["regime"]["status"], "active")

            # Same-week Monday NEUTRAL report must NOT override Friday P1 CSV.
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-14.md",
                code="SOX", analysis_date="2026-12-14", data_date="2026-12-14",
                verdict_heading="NEUTRAL — 宽度中性",
            )
            snap_same_wk = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 19))
            self.assertEqual(snap_same_wk["nhnl"]["reviewed_state"], "P1")

            # Half-week (Tuesday-only) PX data after exactly 1 complete PX week must remain in-progress (watch, not active).
            half_rows = []
            for fri_str in [d.strftime("%Y-%m-%d") for d in pd.date_range("2026-10-09", "2026-11-20", freq="W-FRI")]:
                for day in pd.bdate_range(end=fri_str, periods=5):
                    half_rows.append({
                        "date": day.strftime("%Y-%m-%d"), "nh": 1, "nl": 1,
                        "daily_nhnl": 0, "weekly_nhnl": 0, "weekly_ratio": 0.0,
                        "n_eligible": 30, "index_close": 100.0,
                    })
            for fri_str in ("2026-11-27", "2026-12-04", "2026-12-11"):
                for day in pd.bdate_range(end=fri_str, periods=5):
                    half_rows.append({
                        "date": day.strftime("%Y-%m-%d"), "nh": 0, "nl": 0,
                        "daily_nhnl": 0, "weekly_nhnl": 0, "weekly_ratio": 0.0,
                        "n_eligible": 30, "index_close": 100.0,
                    })
            for day_str in ("2026-12-14", "2026-12-15"):  # Mon-Tue only (second PX week, incomplete)
                half_rows.append({
                    "date": day_str, "nh": 0, "nl": 0,
                    "daily_nhnl": 0, "weekly_nhnl": 0, "weekly_ratio": 0.0,
                    "n_eligible": 30, "index_close": 100.0,
                })
            pd.DataFrame(half_rows).to_csv(cache_root / "nhnl" / "nhnl_daily_SOX.csv", index=False)
            for old in monitor_dir.glob("monitor-nhnl-bottom-*"):
                old.unlink()
            snap_half = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 19))
            self.assertTrue(snap_half["nhnl"]["week_in_progress"])
            self.assertEqual(snap_half["regime"]["status"], "watch")
            self.assertEqual(snap_half["regime"]["streak_weeks"], 1)

    def test_e2e_p5_residual_and_pending_p1_reappear_via_breadth_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            # Bear leg anchor 2026-12-04; P5 triggered 2026-11-27 -> residual, filtered out.
            bear_cj = _make_cycles_json(
                "bear", "confirmed", start_date="2026-10-01", extreme_date="2026-12-04",
                latest_date="2026-12-18", reverse_line=96.0,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(bear_cj), encoding="utf-8")
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [("2026-10-01", 120.0), ("2026-12-04", 80.0), ("2026-12-18", 85.0)],
            )
            weeks = [(d.strftime("%Y-%m-%d"), 0.1, 2, 1) for d in pd.date_range("2026-09-18", "2026-11-20", freq="W-FRI")]
            weeks += [
                ("2026-11-27", 0.5, 6, 0),  # P5 trigger before bear anchor 2026-12-04
                ("2026-12-04", 0.0, 1, 1),
                ("2026-12-11", 0.0, 1, 1),
                ("2026-12-18", 0.0, 1, 1),
            ]
            _write_breadth_csv(cache_root / "nhnl" / "nhnl_daily_SOX.csv", weeks)
            snap_res = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_res["nhnl"]["reviewed_state"], "P5")
            self.assertEqual(snap_res["regime"]["status"], "none")
            self.assertEqual(snap_res["regime"]["filtered_reason"], "residual_p5")

            # Pending rally continuing P1 vs reappearing P1 through full close.csv + breadth CSV.
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [
                    ("2026-10-01", 120.0),
                    ("2026-11-20", 80.0),
                    ("2026-11-27", 100.0),  # +25% confirms pending rally (start=2026-11-20)
                    ("2026-12-04", 102.0),
                    ("2026-12-11", 101.0),
                    ("2026-12-18", 99.0),
                ],
            )
            pending_cj = _make_cycles_json(
                "bull", "pending", start_date="2026-11-20", start_close=80.0,
                extreme_date="2026-12-04", extreme_close=102.0, latest_date="2026-12-18",
                latest_close=99.0, void_line=80.0, settle_line=120.0, settle_date="2027-05-19", reverse_line=81.6,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(pending_cj), encoding="utf-8")
            cont_weeks = [(d.strftime("%Y-%m-%d"), 0.0, 1, 1) for d in pd.date_range("2026-09-18", "2026-11-13", freq="W-FRI")]
            cont_weeks += [
                ("2026-11-20", -0.8, 0, 10),
                ("2026-11-27", -0.8, 0, 10),
                ("2026-12-04", -0.8, 0, 10),
                ("2026-12-11", -0.8, 0, 10),
                ("2026-12-18", -0.8, 0, 10),
            ]
            _write_breadth_csv(cache_root / "nhnl" / "nhnl_daily_SOX.csv", cont_weeks)
            snap_cont = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_cont["regime"]["status"], "none")
            self.assertEqual(snap_cont["regime"]["filtered_reason"], "continuing_p1")

            reap_weeks = list(cont_weeks)
            reap_weeks[-2] = ("2026-12-11", 0.5, 6, 0)  # non-P1 inside pending leg
            _write_breadth_csv(cache_root / "nhnl" / "nhnl_daily_SOX.csv", reap_weeks)
            snap_reap = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_reap["regime"]["status"], "active")
            self.assertEqual(snap_reap["regime"]["prompt"], "强冲突：再次投降")

    def test_stale_previous_rally_bull_report_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json(
                "bull", "pending", start_date="2026-11-20", latest_date="2026-12-18",
                void_line=8408.59, settle_line=14634.72, settle_date="2027-05-19", reverse_line=9000.0,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "SOX-close.csv", [("2026-11-20", 8408.59), ("2026-12-18", 10194.41)])
            (monitor_dir / "monitor-index-cycle-bull-SOX-2026-03-15.md").write_text(
                """# SOX 历史牛市周期

> **分析日期：2026-03-15；行情数据截至：2026-03-13。**

## 当前反弹：能否升级为牛市

旧反弹。
""",
                encoding="utf-8",
            )
            snap = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertIsNone(snap["cycle"]["bull_report"])

    def test_every_cell_renders_without_advice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            for kind, stage in (("bull", "confirmed"), ("bull", "pending"), ("bear", "confirmed")):
                extra = {"void_line": 90.0, "settle_line": 150.0, "settle_date": "2027-05-19"} if stage == "pending" else {}
                cj = _make_cycles_json(kind, stage, latest_date="2026-12-18", **extra)
                (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
                _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-12-11", 99.0), ("2026-12-18", 100.0)])
                snap = br.build_snapshot("NDX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
                state = snap["cycle"]["state"]
                for code in br.NHNL_STATES:
                    with self.subTest(state=state, nhnl=code):
                        snap["nhnl"].update(available=True, reviewed_state=code, script_state=code, conflict_evaluated=True)
                        snap["regime"] = br.evaluate_regime(
                            state, code, p1_reappeared=True, anchor_date=date(2026, 1, 1), p5_trigger_date=date(2026, 1, 10))
                        self.assertNotIn("action", snap["regime"])
                        md = br.render_markdown(snap)
                        self.assertEqual(find_banned(md), [])
                        self.assertIn(f"**当前状态：{br.STATE_PHRASES[state]}；", md)

    def test_advice_quoted_from_a_breadth_report_blocks_the_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-12-11", 99.0), ("2026-12-18", 100.0)])
            report = monitor_dir / "monitor-nhnl-bottom-NDX-2026-12-18.md"
            _write_nhnl_report(report, code="NDX", verdict_heading="P6 — 宽度回调", universe=101)
            args = ["--code", "NDX", "--cache-root", str(cache_root), "--monitor-dir", str(monitor_dir),
                    "--analysis-date", "2026-12-18", "--write"]
            text = report.read_text(encoding="utf-8")
            report.write_text(text.replace("前哨股跌破 52 周低点。", "破位后不接飞刀。"), encoding="utf-8")
            with self.assertRaisesRegex(WordingError, "接飞刀"):
                br.run(args)
            self.assertFalse(list(monitor_dir.glob("monitor-market-regime-*")))

    def test_us_holiday_and_sunday_as_of_freshness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            # Christmas Friday 2026-12-25: on Monday 2026-12-28, Thu 2026-12-24 close is fresh.
            cj = _make_cycles_json("bull", "confirmed", latest_date="2026-12-24")
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-12-11", 98.0), ("2026-12-18", 99.0), ("2026-12-24", 100.0)])
            snap_mon = br.build_snapshot("NDX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 28))
            self.assertEqual(snap_mon["cycle"]["freshness"], "最新")

            # Sunday --as-of 2026-12-20: Friday 2026-12-18 close is fresh.
            cj_fri = _make_cycles_json("bull", "confirmed", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj_fri), encoding="utf-8")
            snap_sun = br.build_snapshot("NDX", cache_root=cache_root, monitor_dir=monitor_dir, as_of=date(2026, 12, 20))
            self.assertEqual(snap_sun["cycle"]["freshness"], "最新")

    def test_bull_p5_p6_wording_legacy_report_skip_and_json_write_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-12-11", 99.0), ("2026-12-18", 100.0)])
            # Legacy NH-NL report missing 一分钟白话速读 must be skipped without crashing.
            (monitor_dir / "monitor-nhnl-bottom-NDX-2026-11-20.md").write_text("# Old legacy report\n", encoding="utf-8")
            _write_nhnl_report(monitor_dir / "monitor-nhnl-bottom-NDX-2026-12-18.md", code="NDX", verdict_heading="P5 — 宽度牛市确认", universe=101)
            snap = br.build_snapshot("NDX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            md = br.render_markdown(snap)
            self.assertIn("与周期一致（无冲突）", md)
            self.assertIn("无（与周期一致）", md)
            self.assertNotIn("无信号/未判冲突", md)
            self.assertIn("已跳过旧格式", md)

            # --format json --write without --output is rejected; with --output succeeds.
            with self.assertRaises(ValueError):
                br.run(["--code", "NDX", "--cache-root", str(cache_root), "--monitor-dir", str(monitor_dir), "--analysis-date", "2026-12-18", "--format", "json", "--write"])
            out_json = Path(tmp) / "out.json"
            _, saved = br.run(["--code", "NDX", "--cache-root", str(cache_root), "--monitor-dir", str(monitor_dir), "--analysis-date", "2026-12-18", "--format", "json", "--output", str(out_json)])
            self.assertEqual(saved, out_json)
            self.assertTrue(out_json.exists())

    def test_cycle_bull_report_data_date_without_colon_is_linked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json(
                "bull", "pending", start_date="2026-11-20", latest_date="2026-12-18",
                void_line=8408.59, settle_line=14634.72, settle_date="2027-05-19", reverse_line=8155.53,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "SOX-close.csv", [("2026-11-20", 8408.59), ("2026-12-18", 10194.41)])
            bull_path = monitor_dir / "monitor-index-cycle-bull-SOX-2026-12-21.md"
            bull_path.write_text(
                """# 费城半导体指数历史牛市周期

> **分析日期：2026-12-21；市场数据截至 2026-12-18。**

<!-- cycle-table:start -->
| 序号 | 起始日 | 终止日/当前最高日 | 持续天数 | 幅度 | 主要原因 |
|---|---|---|---|---|---|
| 本轮反弹 | 2026-11-20 | 2026-12-18 | 28 | +21.2% | 反弹 |
<!-- cycle-table:end -->

## 当前反弹：能否升级为牛市

升级为新牛市约 70%，反弹作废约 30%。
""",
                encoding="utf-8",
            )
            # Both auto-discovery and explicit --cycle-bull-report must accept the report of this leg.
            for explicit in (None, bull_path):
                with self.subTest(explicit=bool(explicit)):
                    snap = br.build_snapshot(
                        "SOX", cache_root=cache_root, monitor_dir=monitor_dir,
                        analysis_date=date(2026, 12, 21), cycle_bull_report=explicit,
                    )
                    self.assertEqual(snap["cycle"]["bull_report"], str(bull_path))

    def test_non_adjacent_and_incomplete_prior_weeks_do_not_confirm_two_weeks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", start_date="2025-01-01", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [("2025-01-01", 60.0), ("2026-10-30", 90.0), ("2026-12-18", 100.0)],
            )
            # Case A: 7 weeks apart (2026-10-30 and 2026-12-18) must NOT count as consecutive 2 weeks.
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-10-30.md",
                code="SOX", analysis_date="2026-10-30", data_date="2026-10-30",
                verdict_heading="P0 — 宽度转熊预警",
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX", analysis_date="2026-12-18", data_date="2026-12-18",
                verdict_heading="P0 — 宽度转熊预警",
            )
            snap_gap = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_gap["regime"]["status"], "watch")
            self.assertEqual(snap_gap["regime"]["streak_weeks"], 1)

            # Case B: adjacent prior week has Monday-only data (2026-12-07) -> incomplete, must NOT count.
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-07.md",
                code="SOX", analysis_date="2026-12-07", data_date="2026-12-07",
                verdict_heading="P0 — 宽度转熊预警",
            )
            snap_inc = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_inc["regime"]["status"], "watch")
            self.assertEqual(snap_inc["regime"]["streak_weeks"], 1)

    def test_same_week_nhnl_friday_kept_when_cycle_is_thursday(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", latest_date="2026-12-17")  # Thursday
            (cache_root / "index-cycle" / "NDX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "NDX-close.csv", [("2026-12-11", 99.0), ("2026-12-17", 100.0)])
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-NDX-2026-12-18.md",  # Friday, same ISO week
                code="NDX", analysis_date="2026-12-18", data_date="2026-12-18",
                verdict_heading="P0 — 宽度转熊预警", universe=101,
            )
            snap = br.build_snapshot(
                "NDX", cache_root=cache_root, monitor_dir=monitor_dir,
                analysis_date=date(2026, 12, 19), latest_trading_day=date(2026, 12, 17),
            )
            self.assertEqual(snap["nhnl"]["freshness"], "最新")
            self.assertTrue(snap["regime"]["conflict_evaluated"])
            self.assertEqual(snap["nhnl"]["data_date"], "2026-12-18")
            self.assertEqual(snap["regime"]["status"], "watch")

    def test_saturday_new_years_day_is_not_prior_dec31_holiday(self) -> None:
        self.assertTrue(br.is_trading_day(date(2021, 12, 31), True))
        self.assertTrue(br.is_trading_day(date(2027, 12, 31), True))
        self.assertFalse(br.is_trading_day(date(2023, 1, 2), True))
        self.assertFalse(br.is_trading_day(date(2026, 12, 25), True))

    def test_e2e_cycle_direction_change_and_both_tuesday_half_week(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            # Prior week (2026-12-11): bear with P0; current week (2026-12-18): settles into bull with P0 -> streak resets to 1.
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [
                    ("2026-10-01", 100.0),
                    ("2026-11-20", 80.0),
                    ("2026-12-11", 85.0),   # still bear on 12-11 (below 96)
                    ("2026-12-18", 105.0),  # breaks prior peak 100 -> confirmed bull on 12-18
                ],
            )
            bull_cj = _make_cycles_json(
                "bull", "confirmed", start_date="2026-11-20", start_close=80.0,
                extreme_date="2026-12-18", extreme_close=105.0,
                latest_date="2026-12-18", latest_close=105.0, reverse_line=84.0,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(bull_cj), encoding="utf-8")
            p0_weeks = [(d.strftime("%Y-%m-%d"), 0.0, 1, 1) for d in pd.date_range("2026-10-02", "2026-11-27", freq="W-FRI")]
            p0_weeks += [
                ("2026-12-04", -0.1, 0, 2),
                ("2026-12-11", -0.1, 0, 2),  # P0 while bear
                ("2026-12-18", -0.1, 0, 2),  # P0 after switching to bull
            ]
            _write_breadth_csv(cache_root / "nhnl" / "nhnl_daily_SOX.csv", p0_weeks)
            snap_flip = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            self.assertEqual(snap_flip["cycle"]["state"], "bull")
            self.assertEqual(snap_flip["regime"]["status"], "watch")
            self.assertEqual(snap_flip["regime"]["streak_weeks"], 1)

            # Both cycle and NH-NL only through Tuesday 2026-12-15, run on Saturday 2026-12-19 -> still in progress (watch).
            tue_cj = _make_cycles_json(
                "bull", "confirmed", start_date="2025-01-01",
                latest_date="2026-12-15", latest_close=100.0, reverse_line=80.0,
            )
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(tue_cj), encoding="utf-8")
            _write_close_csv(
                cache_root / "index-cycle" / "SOX-close.csv",
                [("2025-01-01", 60.0), ("2026-12-11", 99.0), ("2026-12-15", 100.0)],
            )
            tue_rows = []
            for fri_str in [d.strftime("%Y-%m-%d") for d in pd.date_range("2026-10-09", "2026-11-20", freq="W-FRI")]:
                for day in pd.bdate_range(end=fri_str, periods=5):
                    tue_rows.append({"date": day.strftime("%Y-%m-%d"), "nh": 1, "nl": 1, "daily_nhnl": 0, "weekly_nhnl": 0, "weekly_ratio": 0.0, "n_eligible": 30, "index_close": 100.0})
            for fri_str in ("2026-11-27", "2026-12-04", "2026-12-11"):
                for day in pd.bdate_range(end=fri_str, periods=5):
                    tue_rows.append({"date": day.strftime("%Y-%m-%d"), "nh": 0, "nl": 0, "daily_nhnl": 0, "weekly_nhnl": 0, "weekly_ratio": 0.0, "n_eligible": 30, "index_close": 100.0})
            for day_str in ("2026-12-14", "2026-12-15"):
                tue_rows.append({"date": day_str, "nh": 0, "nl": 0, "daily_nhnl": 0, "weekly_nhnl": 0, "weekly_ratio": 0.0, "n_eligible": 30, "index_close": 100.0})
            pd.DataFrame(tue_rows).to_csv(cache_root / "nhnl" / "nhnl_daily_SOX.csv", index=False)
            snap_tue = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 19))
            self.assertTrue(snap_tue["nhnl"]["week_in_progress"])
            self.assertEqual(snap_tue["regime"]["status"], "watch")
            self.assertEqual(snap_tue["regime"]["streak_weeks"], 1)

    def test_prior_week_superseded_review_report_is_disclosed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir = self._setup_workspace(Path(tmp))
            cj = _make_cycles_json("bull", "confirmed", start_date="2025-01-01", latest_date="2026-12-18")
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(json.dumps(cj), encoding="utf-8")
            _write_close_csv(cache_root / "index-cycle" / "SOX-close.csv", [("2025-01-01", 60.0), ("2026-12-11", 99.0), ("2026-12-18", 100.0)])
            weeks = [(d.strftime("%Y-%m-%d"), 0.0, 1, 1) for d in pd.date_range("2026-10-09", "2026-12-18", freq="W-FRI")]
            _write_breadth_csv(cache_root / "nhnl" / "nhnl_daily_SOX.csv", weeks)
            # Prior week has a Thursday-cutoff human review report (2026-12-10), superseded by Friday CSV (2026-12-11).
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-10.md",
                code="SOX", analysis_date="2026-12-10", data_date="2026-12-10",
                verdict_heading="NEUTRAL（名义）— 实质为 P0 宽度转熊预警",
            )
            snap = br.build_snapshot("SOX", cache_root=cache_root, monitor_dir=monitor_dir, analysis_date=date(2026, 12, 18))
            md = br.render_markdown(snap)
            self.assertTrue(any("monitor-nhnl-bottom-SOX-2026-12-10.md" in n for n in snap["nhnl"]["notes"]))
            self.assertIn("早于同周 CSV", md)
            self.assertIn("复核状态 P0", md)


if __name__ == "__main__":
    unittest.main()

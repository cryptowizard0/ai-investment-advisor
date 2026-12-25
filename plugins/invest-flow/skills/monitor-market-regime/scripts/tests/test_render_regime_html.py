import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_regime as br  # noqa: E402
import render_regime_html as rrh  # noqa: E402


def _write_close_csv(path: Path, start: date, values: list[float]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    idx = pd.bdate_range(start=start, periods=len(values))
    lines = ["date,close", *[f"{d.strftime('%Y-%m-%d')},{v:.2f}" for d, v in zip(idx, values)]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_pe_csv(path: Path, end_day: date, count: int = 120, base: float = 28.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    dates = [end_day - timedelta(days=7 * (count - 1 - i)) for i in range(count)]
    rows = [
        f"{d.isoformat()},{base + ((i % 15) - 7) * 1.1:.2f}"
        for i, d in enumerate(dates)
    ]
    path.write_text("date,pe\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def _write_breadth_csv(
    path: Path,
    end_friday: date,
    weeks: int = 56,
    *,
    last_ratios: list[float] | None = None,
    n_eligible: int = 30,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    ratios = [0.15 if (i % 7) else -0.10 for i in range(weeks)]
    if last_ratios:
        ratios[-len(last_ratios) :] = last_ratios
    rows = []
    for i, r in enumerate(ratios):
        fri = end_friday - timedelta(days=7 * (weeks - 1 - i))
        nh = max(0, int(round(max(r, 0.0) * n_eligible / 5)))
        nl = max(0, int(round(max(-r, 0.0) * n_eligible / 5)))
        for d in pd.bdate_range(end=pd.Timestamp(fri), periods=5):
            rows.append({
                "date": d.strftime("%Y-%m-%d"),
                "nh": nh,
                "nl": nl,
                "daily_nhnl": nh - nl,
                "weekly_nhnl": (nh - nl) * 5,
                "weekly_ratio": r,
                "n_eligible": n_eligible,
                "index_close": 100.0 + i * 0.5,
            })
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def _write_nhnl_report(
    path: Path,
    *,
    code: str,
    analysis_date: str,
    data_date: str,
    verdict_heading: str,
    universe: int = 30,
) -> Path:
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
    return path


def _write_cycle_bull_report(path: Path, *, code: str, data_date: str, leg_start: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""# {code} 历史牛市周期分析

> 分析日期：{data_date}；数据截至 {data_date}

<!-- cycle-table:start -->
| 序号 | 起始日 | 终止日 | 持续天数 | 幅度 | 主要原因 |
|---|---|---|---|---|---|
| (本轮至今) | {leg_start} | {data_date} | 28 | +25.0% | AI 反弹 |
<!-- cycle-table:end -->

## 当前反弹：状态分界与历史同类情形

历史同类情形：样本不足。
""",
        encoding="utf-8",
    )
    return path


def _make_full_sox_fixture(root: Path) -> dict[str, Path]:
    """Create a complete SOX fixture (pending rally + script P6 / reviewed P0 override + all sub-reports)."""
    cache_root = root / "cache"
    monitor_dir = root / "monitor"
    monitor_dir.mkdir(parents=True, exist_ok=True)

    # Multi-year price curve: bull -> bear -> pending rally (+25% off trough, still below prior peak)
    # 2023-01-02 to ~2026-12-18 (~1035 business days)
    closes = (
        [5000.0 + i * 24.0 for i in range(400)]          # up to 14576
        + [14576.0 - i * 19.0 for i in range(320)]       # down to 8515
        + [8515.0 + i * 7.5 for i in range(280)]         # up to ~10607 (pending rally)
    )
    # Build dates ending cleanly on Friday 2026-12-18
    bdates = pd.bdate_range(end=pd.Timestamp("2026-12-18"), periods=len(closes))
    close_path = cache_root / "index-cycle" / "SOX-close.csv"
    close_path.parent.mkdir(parents=True, exist_ok=True)
    close_path.write_text(
        "date,close\n"
        + "\n".join(f"{d.strftime('%Y-%m-%d')},{v:.2f}" for d, v in zip(bdates, closes))
        + "\n",
        encoding="utf-8",
    )

    cycles_json_path = cache_root / "index-cycle" / "SOX-cycles.json"
    cycles_data = {
        "params": {"threshold": 0.2, "guard_days": 180},
        "cycles": [
            {
                "kind": "bull",
                "status": "completed",
                "start_date": bdates[0].strftime("%Y-%m-%d"),
                "end_date": bdates[399].strftime("%Y-%m-%d"),
                "start_close": closes[0],
                "end_close": closes[399],
                "duration_days": 550,
                "return_pct": 191.5,
            },
            {
                "kind": "bear",
                "status": "completed",
                "start_date": bdates[399].strftime("%Y-%m-%d"),
                "end_date": bdates[719].strftime("%Y-%m-%d"),
                "start_close": closes[399],
                "end_close": closes[719],
                "duration_days": 440,
                "return_pct": -41.6,
            },
            {
                "kind": "bull",
                "status": "ongoing",
                "start_date": "2026-11-20",
                "end_date": "2026-12-18",
                "start_close": 8515.0,
                "end_close": closes[-1],
                "duration_days": 28,
                "return_pct": 24.6,
            },
        ],
        "voided_rallies": [],
        "current": {
            "kind": "bull",
            "stage": "pending",
            "start_date": "2026-11-20",
            "start_close": 8515.0,
            "extreme_date": "2026-12-18",
            "extreme_close": closes[-1],
            "latest_date": "2026-12-18",
            "latest_close": closes[-1],
            "reverse_line": round(closes[-1] * 0.8, 2),
            "void_line": 8515.0,
            "settle_line": 14576.0,
            "settle_date": "2027-05-19",
        },
    }
    cycles_json_path.write_text(json.dumps(cycles_data, ensure_ascii=False), encoding="utf-8")

    nhnl_csv = _write_breadth_csv(
        cache_root / "nhnl" / "nhnl_daily_SOX.csv",
        date(2026, 12, 18),
        weeks=56,
        last_ratios=[-0.12, -0.05],
        n_eligible=30,
    )
    pe_csv = _write_pe_csv(cache_root / "index-valuation" / "SOX-pe.csv", date(2026, 12, 18), count=140)

    cycle_bull = _write_cycle_bull_report(
        monitor_dir / "monitor-index-cycle-bull-SOX-2026-12-18.md",
        code="SOX",
        data_date="2026-12-18",
        leg_start="2026-11-20",
    )
    cycle_bear = monitor_dir / "monitor-index-cycle-bear-SOX-2026-12-18.md"
    cycle_bear.write_text("# SOX 历史熊市周期\n", encoding="utf-8")
    cycle_html = monitor_dir / "monitor-index-cycle-SOX-2026-12-18.html"
    cycle_html.write_text("<!doctype html><title>cycle</title>", encoding="utf-8")

    nhnl_md = _write_nhnl_report(
        monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
        code="SOX",
        analysis_date="2026-12-18",
        data_date="2026-12-18",
        verdict_heading="P6（名义）— 实质为 P0 宽度转熊预警",
        universe=30,
    )
    nhnl_html = monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.html"
    nhnl_html.write_text("<!doctype html><title>nhnl</title>", encoding="utf-8")

    val_md = monitor_dir / "monitor-index-valuation-SOX-2026-12-18.md"
    val_md.write_text("# SOX 估值\n", encoding="utf-8")

    # Generate finished regime Markdown report via Phase 1 CLI
    _, regime_md = br.run([
        "--code", "SOX",
        "--cache-root", str(cache_root),
        "--monitor-dir", str(monitor_dir),
        "--analysis-date", "2026-12-18",
        "--as-of", "2026-12-18",
        "--write",
    ])
    assert regime_md is not None

    return {
        "cache_root": cache_root,
        "monitor_dir": monitor_dir,
        "regime_md": regime_md,
        "cycle_bull": cycle_bull,
        "cycle_bear": cycle_bear,
        "cycle_html": cycle_html,
        "nhnl_md": nhnl_md,
        "nhnl_html": nhnl_html,
        "val_md": val_md,
        "nhnl_csv": nhnl_csv,
        "pe_csv": pe_csv,
    }


class LabelLayoutTests(unittest.TestCase):
    def test_resolve_label_positions_prevents_overlap_even_for_identical_y(self) -> None:
        items = [
            {"raw_y": 100.0, "text": "A", "priority": 0},
            {"raw_y": 100.0, "text": "B", "priority": 1},
            {"raw_y": 101.0, "text": "C", "priority": 2},
            {"raw_y": 102.0, "text": "D", "priority": 3},
        ]
        placed = rrh.resolve_label_positions(items, y_min=20.0, y_max=220.0, min_gap=18.0)
        ys = [p["placed_y"] for p in placed]
        for a, b in zip(ys, ys[1:]):
            self.assertGreaterEqual(b - a, 17.99)
        self.assertGreaterEqual(ys[0], 20.0)
        self.assertLessEqual(ys[-1], 220.0)

    def test_resolve_label_positions_clamps_bottom_cluster_upward(self) -> None:
        items = [
            {"raw_y": 215.0, "text": "A", "priority": 0},
            {"raw_y": 218.0, "text": "B", "priority": 1},
            {"raw_y": 220.0, "text": "C", "priority": 2},
        ]
        placed = rrh.resolve_label_positions(items, y_min=20.0, y_max=220.0, min_gap=18.0)
        ys = [p["placed_y"] for p in placed]
        self.assertLessEqual(ys[-1], 220.0)
        for a, b in zip(ys, ys[1:]):
            self.assertGreaterEqual(b - a, 17.99)


class RenderRegimeHtmlTests(unittest.TestCase):
    def test_complete_data_self_contained_links_scope_and_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _make_full_sox_fixture(Path(tmp))
            out = rrh.run([
                "--report", str(fx["regime_md"]),
                "--cache-root", str(fx["cache_root"]),
                "--as-of", "2026-12-18",
            ])
            self.assertEqual(out.name, "monitor-market-regime-SOX-2026-12-18.html")
            page = out.read_text(encoding="utf-8")

            # Offline self-contained & theme support
            self.assertIn("<!doctype html>", page)
            self.assertIn("prefers-color-scheme:dark", page)
            self.assertNotIn("http://", page)
            self.assertNotIn("https://", page)
            self.assertNotIn("置信度", page)

            # Scope badges for industry + small sample + cyclical earnings
            self.assertIn("行业指数 · 名义 30 只", page)
            self.assertIn("只代表半导体行业，不代表大盘", page)
            self.assertIn("宽度样本小，单只股票影响大", page)
            self.assertIn("盈利周期股", page)

            # Links back to regime md and all existing sub-reports
            self.assertIn('href="monitor-market-regime-SOX-2026-12-18.md"', page)
            self.assertIn('href="monitor-index-cycle-SOX-2026-12-18.html"', page)
            self.assertIn('href="monitor-index-cycle-bull-SOX-2026-12-18.md"', page)
            self.assertIn('href="monitor-index-cycle-bear-SOX-2026-12-18.md"', page)
            self.assertIn('href="monitor-nhnl-bottom-SOX-2026-12-18.html"', page)
            self.assertIn('href="monitor-nhnl-bottom-SOX-2026-12-18.md"', page)
            self.assertIn('href="monitor-index-valuation-SOX-2026-12-18.md"', page)

            # All 8 required sections present
            self.assertIn("反弹（牛市待确认）", page)
            self.assertIn("未获宽度支持", page)
            self.assertIn("当前状态：反弹，牛市待确认；未获宽度支持", page)
            self.assertIn("不是买卖点", page)
            self.assertIn("cycle 定牛熊", page)
            self.assertIn("一分钟白话速读", page)
            self.assertIn("价格主图（牛熊着色 + 价位线）", page)
            self.assertIn("宽度副图", page)
            self.assertIn("估值副图", page)
            self.assertIn("冲突规则矩阵（27 格全定义）", page)
            self.assertIn("关键价位梯子", page)
            self.assertIn("转牛观察日", page)
            self.assertIn("NH-NL 非点位触发条件", page)

            # Override highlights both reviewed (P0) and dashed script (P6) cells
            self.assertIn("cell-current", page)
            self.assertIn("cell-script", page)
            self.assertIn("脚本 P6 / 复核 P0", page)
            self.assertIn("历史同类情形：样本不足。", page)

            # Non-overwriting (1) suffix on repeat run
            again = rrh.run([
                "--report", str(fx["regime_md"]),
                "--cache-root", str(fx["cache_root"]),
                "--as-of", "2026-12-18",
            ])
            self.assertEqual(again.name, "monitor-market-regime-SOX-2026-12-18(1).html")

    def test_missing_breadth_and_valuation_render_no_data_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            monitor_dir = root / "monitor"
            monitor_dir.mkdir(parents=True, exist_ok=True)

            # SPX (broad-base) with cycle cache ONLY — missing both NH-NL and valuation
            _write_close_csv(
                cache_root / "index-cycle" / "SPX-close.csv",
                date(2025, 1, 2),
                [5000.0 + i * 3.0 for i in range(180)],
            )
            cycles_path = cache_root / "index-cycle" / "SPX-cycles.json"
            cycles_path.write_text(
                json.dumps({
                    "params": {"threshold": 0.2, "guard_days": 180},
                    "cycles": [
                        {
                            "kind": "bull",
                            "status": "ongoing",
                            "start_date": "2025-01-02",
                            "end_date": "2025-09-12",
                            "start_close": 5000.0,
                            "end_close": 5537.0,
                            "duration_days": 253,
                            "return_pct": 10.74,
                        }
                    ],
                    "voided_rallies": [],
                    "current": {
                        "kind": "bull",
                        "stage": "confirmed",
                        "start_date": "2025-01-02",
                        "start_close": 5000.0,
                        "extreme_date": "2025-09-12",
                        "extreme_close": 5537.0,
                        "latest_date": "2025-09-12",
                        "latest_close": 5537.0,
                        "reverse_line": 4429.6,
                    },
                }),
                encoding="utf-8",
            )

            out = rrh.run([
                "--code", "SPX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2025-09-12",
                "--as-of", "2025-09-12",
            ])
            page = out.read_text(encoding="utf-8")

            # Broad-base badge without sector/small-sample warnings
            self.assertIn("宽基指数 · 名义 500 只", page)
            self.assertNotIn('class="badge scope-warn"', page)
            self.assertNotIn("宽度样本小", page)

            # Missing breadth and valuation placeholders + bull safety reminder
            self.assertGreaterEqual(page.count("无数据"), 4)
            self.assertIn("chart-empty", page)
            self.assertIn("未判冲突（无数据）", page)
            self.assertIn("没有预警不等于安全", page)
            # No dead links when no sub-reports exist
            self.assertNotIn("monitor-nhnl-bottom-SPX", page)
            self.assertNotIn("monitor-index-valuation-SPX", page)

    def test_active_prompt_and_watch_prompt_render_expected_badges(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            monitor_dir = root / "monitor"
            monitor_dir.mkdir(parents=True, exist_ok=True)

            # NDX in confirmed bull with 2 consecutive weeks of P0 -> active 内部转弱 / 暂停加仓
            bdates = pd.bdate_range(end=pd.Timestamp("2026-12-18"), periods=300)
            close_path = cache_root / "index-cycle" / "NDX-close.csv"
            close_path.parent.mkdir(parents=True, exist_ok=True)
            close_path.write_text(
                "date,close\n"
                + "\n".join(f"{d.strftime('%Y-%m-%d')},{16000.0 + i * 20.0:.2f}" for i, d in enumerate(bdates))
                + "\n",
                encoding="utf-8",
            )
            _write_breadth_csv(
                cache_root / "nhnl" / "nhnl_daily_NDX.csv",
                date(2026, 12, 18),
                weeks=56,
                last_ratios=[-0.25, -0.25],
                n_eligible=101,
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-NDX-2026-12-11.md",
                code="NDX",
                analysis_date="2026-12-11",
                data_date="2026-12-11",
                verdict_heading="P0 — 宽度转熊预警",
                universe=101,
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-NDX-2026-12-18.md",
                code="NDX",
                analysis_date="2026-12-18",
                data_date="2026-12-18",
                verdict_heading="P0 — 宽度转熊预警",
                universe=101,
            )

            out = rrh.run([
                "--code", "NDX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
            ])
            page = out.read_text(encoding="utf-8")
            self.assertIn("内部转弱", page)
            self.assertIn("当前状态：牛市；内部转弱", page)
            self.assertIn("熊市确认线", page)
            self.assertIn("冲突解读", page)
            self.assertIn("cell-current", page)

            # Now test 1-week watch (override week-in-progress -> 1/2 week watch)
            out_watch = rrh.run([
                "--code", "NDX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
                "--week-in-progress",
                "--output", str(monitor_dir / "watch.html"),
            ])
            watch_page = out_watch.read_text(encoding="utf-8")
            self.assertIn("内部转弱（待观察）", watch_page)
            self.assertNotIn("待观察：", watch_page)
            self.assertIn("当前·待观察", watch_page)
            self.assertIn("本周未走完", watch_page)

    def test_sector_index_star50_alias_and_snapshot_json_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            monitor_dir = root / "monitor"
            monitor_dir.mkdir(parents=True, exist_ok=True)

            # 000688 (STAR50) with cycles.json only (no close CSV, no NH-NL, no PE)
            cycles_path = cache_root / "index-cycle" / "000688-cycles.json"
            cycles_path.parent.mkdir(parents=True, exist_ok=True)
            cycles_path.write_text(
                json.dumps({
                    "params": {"threshold": 0.2, "guard_days": 180},
                    "cycles": [
                        {
                            "kind": "bear",
                            "status": "ongoing",
                            "start_date": "2026-06-01",
                            "end_date": "2026-12-18",
                            "start_close": 1200.0,
                            "end_close": 900.0,
                            "duration_days": 200,
                            "return_pct": -25.0,
                        }
                    ],
                    "voided_rallies": [],
                    "current": {
                        "kind": "bear",
                        "stage": "confirmed",
                        "start_date": "2026-06-01",
                        "start_close": 1200.0,
                        "extreme_date": "2026-12-18",
                        "extreme_close": 900.0,
                        "latest_date": "2026-12-18",
                        "latest_close": 900.0,
                        "reverse_line": 1080.0,
                    },
                }),
                encoding="utf-8",
            )

            snap_json_path = root / "snap.json"
            br.run([
                "--code", "STAR50",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
                "--format", "json",
                "--output", str(snap_json_path),
            ])

            out = rrh.run([
                "--snapshot-json", str(snap_json_path),
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
            ])
            self.assertEqual(out.name, "monitor-market-regime-000688-2026-12-18.html")
            page = out.read_text(encoding="utf-8")
            self.assertIn("板块指数 · 名义 50 只", page)
            self.assertIn("只代表科创板核心科技板块，不代表A股全市场", page)
            self.assertIn("宽度样本小，单只股票影响大", page)
            self.assertIn("周期峰谷点位", page)
            self.assertIn("牛市确认", page)

    def test_stale_breadth_shows_expired_and_no_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            monitor_dir = root / "monitor"
            monitor_dir.mkdir(parents=True, exist_ok=True)

            bdates = pd.bdate_range(end=pd.Timestamp("2026-12-18"), periods=260)
            close_path = cache_root / "index-cycle" / "NDX-close.csv"
            close_path.parent.mkdir(parents=True, exist_ok=True)
            close_path.write_text(
                "date,close\n"
                + "\n".join(f"{d.strftime('%Y-%m-%d')},{16000.0 + i * 25.0:.2f}" for i, d in enumerate(bdates))
                + "\n",
                encoding="utf-8",
            )
            # Breadth ends 1 week earlier (2026-12-11, different ISO week from 2026-12-18)
            _write_breadth_csv(
                cache_root / "nhnl" / "nhnl_daily_NDX.csv",
                date(2026, 12, 11),
                weeks=20,
                n_eligible=101,
            )
            out = rrh.run([
                "--code", "NDX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
            ])
            page = out.read_text(encoding="utf-8")
            self.assertIn("未判冲突（跨周过期）", page)
            self.assertIn("跨周过期（不判冲突）", page)
            self.assertIn("bar-pos", page)

    def test_bear_p1_and_flat_series_render_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            monitor_dir = root / "monitor"
            monitor_dir.mkdir(parents=True, exist_ok=True)

            # Flat price & flat P/E series (edge case for Y-axis scaling)
            _write_close_csv(cache_root / "index-cycle" / "SOX-close.csv", date(2026, 12, 14), [8000.0] * 5)
            (cache_root / "index-cycle" / "SOX-cycles.json").write_text(
                json.dumps({
                    "params": {"threshold": 0.2, "guard_days": 180},
                    "cycles": [
                        {
                            "kind": "bear",
                            "status": "ongoing",
                            "start_date": "2026-08-01",
                            "end_date": "2026-12-18",
                            "start_close": 11000.0,
                            "end_close": 8000.0,
                            "duration_days": 139,
                            "return_pct": -27.27,
                        }
                    ],
                    "voided_rallies": [],
                    "current": {
                        "kind": "bear",
                        "stage": "confirmed",
                        "start_date": "2026-08-01",
                        "start_close": 11000.0,
                        "extreme_date": "2026-12-18",
                        "extreme_close": 8000.0,
                        "latest_date": "2026-12-18",
                        "latest_close": 8000.0,
                        "reverse_line": 9600.0,
                    },
                }),
                encoding="utf-8",
            )
            _write_breadth_csv(
                cache_root / "nhnl" / "nhnl_daily_SOX.csv",
                date(2026, 12, 18),
                weeks=4,
                last_ratios=[-0.70],
                n_eligible=30,
            )
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX",
                analysis_date="2026-12-18",
                data_date="2026-12-18",
                verdict_heading="P1 — 宽度投降",
                universe=30,
            )
            pe_path = cache_root / "index-valuation" / "SOX-pe.csv"
            pe_path.parent.mkdir(parents=True, exist_ok=True)
            pe_path.write_text("date,pe\n2026-12-11,25.0\n2026-12-18,25.0\n", encoding="utf-8")

            out = rrh.run([
                "--code", "SOX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
            ])
            page = out.read_text(encoding="utf-8")
            self.assertIn("底部观察区", page)
            self.assertIn("当前状态：熊市；底部观察区", page)
            self.assertIn("val-line", page)

    def test_advice_in_the_authored_conclusion_blocks_the_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _make_full_sox_fixture(Path(tmp))
            md = fx["regime_md"]
            md.write_text(md.read_text(encoding="utf-8").replace("## 核心结论\n", "## 核心结论\n\n动作是不追涨。\n", 1), encoding="utf-8")
            args = ["--report", str(md), "--cache-root", str(fx["cache_root"]), "--as-of", "2026-12-18"]
            with self.assertRaisesRegex(ValueError, "追涨"):
                rrh.run(args)
            self.assertFalse(md.with_suffix(".html").exists() or md.with_suffix(".json").exists())

    def test_rally_history_shows_counts_and_every_case(self) -> None:
        case = {"start_date": "2020-01-01", "trigger_date": "2020-02-01", "peak_date": "2020-03-01",
                "return_pct": 25.0, "outcome": "voided", "void_date": "2020-04-01"}
        cases = [case] * 6 + [{**case, "outcome": "upgraded", "void_date": None}] * 4
        history = {"sufficient": True, "min_cases": 10, "sample_start": "2000-01-01", "sample_end": "2026-12-18",
                   "total": 10, "upgraded": 4, "voided": 6, "reversed": 0, "cases": cases}
        box = rrh._render_rally_history(history)
        self.assertIn("历史同类情形共 10 次，其中 4 次后来升级为牛市，6 次作废。", box)
        self.assertEqual((box.count("<td>升级为牛市</td>"), box.count("<td>作废</td>")), (4, 6))
        self.assertIn("局限", box)
        short = rrh._render_rally_history({**history, "sufficient": False})
        self.assertIn("样本不足", short)
        self.assertNotRegex(short, r"共 \d+ 次|<table")

    def test_scope_error_exits_nonzero(self) -> None:
        self.assertEqual(rrh.main(["--code", "SOXX"]), 1)
        self.assertEqual(rrh.main([]), 1)


def _write_ndx_bull_fixture(root: Path, *, last_ratios: list[float]) -> tuple[Path, Path, Path]:
    """NDX confirmed bull with closes + daily breadth through Friday 2026-12-18."""
    cache_root = root / "cache"
    monitor_dir = root / "monitor"
    monitor_dir.mkdir(parents=True, exist_ok=True)
    bdates = pd.bdate_range(end=pd.Timestamp("2026-12-18"), periods=300)
    close_path = cache_root / "index-cycle" / "NDX-close.csv"
    close_path.parent.mkdir(parents=True, exist_ok=True)
    close_path.write_text(
        "date,close\n"
        + "\n".join(f"{d.strftime('%Y-%m-%d')},{16000.0 + i * 20.0:.2f}" for i, d in enumerate(bdates))
        + "\n",
        encoding="utf-8",
    )
    breadth = _write_breadth_csv(
        cache_root / "nhnl" / "nhnl_daily_NDX.csv",
        date(2026, 12, 18),
        weeks=56,
        last_ratios=last_ratios,
        n_eligible=101,
    )
    return cache_root, monitor_dir, breadth


def _write_bear_sox_cycle(cache_root: Path) -> None:
    _write_close_csv(cache_root / "index-cycle" / "SOX-close.csv", date(2026, 12, 14), [8000.0] * 5)
    (cache_root / "index-cycle" / "SOX-cycles.json").write_text(
        json.dumps({
            "params": {"threshold": 0.2, "guard_days": 180},
            "cycles": [{
                "kind": "bear", "status": "ongoing", "start_date": "2026-08-01", "end_date": "2026-12-18",
                "start_close": 11000.0, "end_close": 8000.0, "duration_days": 139, "return_pct": -27.27,
            }],
            "voided_rallies": [],
            "current": {
                "kind": "bear", "stage": "confirmed", "start_date": "2026-08-01", "start_close": 11000.0,
                "extreme_date": "2026-12-18", "extreme_close": 8000.0, "latest_date": "2026-12-18",
                "latest_close": 8000.0, "reverse_line": 9600.0,
            },
        }),
        encoding="utf-8",
    )


class ReviewRegressionTests(unittest.TestCase):
    def test_report_rerender_pins_original_cutoffs_after_caches_move_on(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _make_full_sox_fixture(Path(tmp))
            md_text = fx["regime_md"].read_text(encoding="utf-8")
            self.assertIn("<!-- regime-inputs:", md_text)

            # Caches move on: three more sessions, a crash, and a newer cycles.json.
            close_path = fx["cache_root"] / "index-cycle" / "SOX-close.csv"
            with close_path.open("a", encoding="utf-8") as fh:
                fh.write("2026-12-21,7000.00\n2026-12-22,6900.00\n2026-12-23,6800.00\n")
            cycles_path = fx["cache_root"] / "index-cycle" / "SOX-cycles.json"
            data = json.loads(cycles_path.read_text(encoding="utf-8"))
            data["current"].update(latest_date="2026-12-23", latest_close=6800.0)
            cycles_path.write_text(json.dumps(data), encoding="utf-8")

            for label, report in (
                ("marker", fx["regime_md"]),
                ("legacy", fx["monitor_dir"] / "monitor-market-regime-SOX-2026-12-18(9).md"),
            ):
                with self.subTest(label):
                    if label == "legacy":
                        report.write_text(
                            "\n".join(ln for ln in md_text.splitlines() if "regime-inputs" not in ln),
                            encoding="utf-8",
                        )
                    out = rrh.run(["--report", str(report), "--cache-root", str(fx["cache_root"])])
                    page = out.read_text(encoding="utf-8")
                    self.assertIn("行情截至 2026-12-18", page)
                    self.assertNotIn("6,800.00", page)
                    self.assertIn("反弹（牛市待确认）", page)

    def test_code_mode_links_back_to_same_day_regime_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _make_full_sox_fixture(Path(tmp))
            out = rrh.run([
                "--code", "SOX",
                "--cache-root", str(fx["cache_root"]),
                "--monitor-dir", str(fx["monitor_dir"]),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
            ])
            page = out.read_text(encoding="utf-8")
            self.assertIn('href="monitor-market-regime-SOX-2026-12-18.md"', page)

    def test_nhnl_html_link_prefers_newest_revision_that_links_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fx = _make_full_sox_fixture(Path(tmp))
            newer = fx["monitor_dir"] / "monitor-nhnl-bottom-SOX-2026-12-18(1).html"
            newer.write_text(
                '<!doctype html><a href="monitor-nhnl-bottom-SOX-2026-12-18.md">md</a>', encoding="utf-8"
            )
            out = rrh.run(["--report", str(fx["regime_md"]), "--cache-root", str(fx["cache_root"])])
            page = out.read_text(encoding="utf-8")
            self.assertIn('href="monitor-nhnl-bottom-SOX-2026-12-18%281%29.html"', page)

    def test_links_never_point_to_future_or_unused_sub_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            monitor_dir = root / "monitor"
            monitor_dir.mkdir(parents=True)
            _write_bear_sox_cycle(cache_root)
            for name in (
                "monitor-index-cycle-bear-SOX-2027-01-08.md",
                "monitor-index-valuation-SOX-2027-01-08.md",
                "monitor-nhnl-bottom-SOX-2027-01-08.html",
            ):
                (monitor_dir / name).write_text("# future\n", encoding="utf-8")
            # Valuation report exists for the day, but the snapshot has no valuation cache.
            (monitor_dir / "monitor-index-valuation-SOX-2026-12-18.md").write_text("# val\n", encoding="utf-8")

            out = rrh.run([
                "--code", "SOX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
            ])
            page = out.read_text(encoding="utf-8")
            self.assertNotIn("2027-01-08", page)
            self.assertNotIn("monitor-index-valuation-SOX", page)
            self.assertNotIn("monitor-nhnl-bottom-SOX", page)

    def test_report_only_breadth_chart_matches_banner(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            monitor_dir = root / "monitor"
            _write_bear_sox_cycle(cache_root)
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX",
                analysis_date="2026-12-18",
                data_date="2026-12-18",
                verdict_heading="P1 — 宽度投降",
            )
            out = rrh.run([
                "--code", "SOX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
            ])
            page = out.read_text(encoding="utf-8")
            self.assertIn("底部观察区", page)
            self.assertIn("宽度读数取自 nhnl 报告", page)
            self.assertNotIn("缺少 nhnl_daily 缓存，不判冲突", page)

    def test_watch_banner_keeps_unverified_flag_for_p3(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            monitor_dir = root / "monitor"
            _write_bear_sox_cycle(cache_root)
            _write_nhnl_report(
                monitor_dir / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX",
                analysis_date="2026-12-18",
                data_date="2026-12-18",
                verdict_heading="P3 — 有效看涨背离",
            )
            out = rrh.run([
                "--code", "SOX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
                "--week-in-progress",
            ])
            page = out.read_text(encoding="utf-8")
            self.assertIn("可能转折（待观察） · 未验证", page)
            self.assertNotIn("待观察：", page)

    def test_midweek_as_of_breadth_chart_stops_at_reading_date(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_root, monitor_dir, breadth = _write_ndx_bull_fixture(Path(tmp), last_ratios=[0.2, 0.1])
            df = pd.read_csv(breadth)
            df.loc[df["date"] == "2026-12-18", "weekly_ratio"] = 0.9  # Friday after the as-of date
            df.to_csv(breadth, index=False)

            snap = br.build_snapshot(
                "NDX",
                cache_root=cache_root,
                monitor_dir=monitor_dir,
                analysis_date=date(2026, 12, 16),
                as_of=date(2026, 12, 16),
            )
            self.assertEqual(snap["nhnl"]["data_date"], "2026-12-16")
            series = rrh.load_chart_series(snap, cache_root=cache_root)
            last_ratio = float(series["breadth_weeks"]["ratio"].iloc[-1])
            self.assertAlmostEqual(last_ratio, snap["nhnl"]["latest_ratio"])
            self.assertNotAlmostEqual(last_ratio, 0.9)

    def test_newer_cycles_json_without_closes_is_clipped_to_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_root = root / "cache"
            cycles_path = cache_root / "index-cycle" / "000688-cycles.json"
            cycles_path.parent.mkdir(parents=True)
            current = {
                "kind": "bear", "stage": "confirmed", "start_date": "2026-06-01", "start_close": 1200.0,
                "extreme_date": "2026-12-18", "extreme_close": 900.0, "latest_date": "2026-12-18",
                "latest_close": 900.0, "reverse_line": 1080.0,
            }
            cycles_path.write_text(json.dumps({
                "cycles": [{"kind": "bear", "status": "ongoing", "start_date": "2026-06-01", "end_date": "2026-12-18",
                            "start_close": 1200.0, "end_close": 900.0}],
                "current": current,
            }), encoding="utf-8")
            snap = br.build_snapshot(
                "STAR50", cache_root=cache_root, monitor_dir=root / "monitor",
                analysis_date=date(2026, 12, 18), as_of=date(2026, 12, 18),
            )
            # Cache moves on: the bear ends and a new rally starts after the snapshot.
            cycles_path.write_text(json.dumps({
                "cycles": [
                    {"kind": "bear", "status": "completed", "start_date": "2026-06-01", "end_date": "2026-12-21",
                     "start_close": 1200.0, "end_close": 850.0},
                    {"kind": "bull", "status": "ongoing", "start_date": "2026-12-21", "end_date": "2027-01-20",
                     "start_close": 850.0, "end_close": 1100.0},
                ],
                "current": {**current, "kind": "bull", "start_date": "2026-12-21", "latest_date": "2027-01-20"},
            }), encoding="utf-8")

            cycles = rrh.load_chart_series(snap, cache_root=cache_root)["cycles"]
            self.assertEqual([c["kind"] for c in cycles], ["bear"])
            self.assertEqual(cycles[-1]["status"], "ongoing")
            self.assertEqual(cycles[-1]["end_date"], "2026-12-18")

    def test_invalid_snapshot_json_is_a_readable_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken = root / "broken.json"
            broken.write_text("{not json", encoding="utf-8")
            cycles_like = root / "SOX-cycles.json"
            cycles_like.write_text(json.dumps({"cycles": [], "current": {}}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "无法解析"):
                rrh.run(["--snapshot-json", str(broken)])
            with self.assertRaisesRegex(ValueError, "不是 build_regime.py"):
                rrh.run(["--snapshot-json", str(cycles_like)])
            self.assertEqual(rrh.main(["--snapshot-json", str(cycles_like)]), 1)

    def test_scheme_b_hierarchy_folding_and_signal_strength_tiers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1) SOX pending × P6 (status-note weak signal): subtle strip, folded appendix after ladder
            fx = _make_full_sox_fixture(root / "sox")
            out_weak = rrh.run([
                "--report", str(fx["regime_md"]),
                "--cache-root", str(fx["cache_root"]),
                "--as-of", "2026-12-18",
            ])
            weak_page = out_weak.read_text(encoding="utf-8")

            # Primary cycle state separated from auxiliary breadth strip + valuation percentile strip;
            # AI conclusion callout sits at the top of .verdict, rally history is shown directly
            # in a div (not collapsed), and neither exposes raw .md filenames.
            verdict_start = weak_page.index('<div class="verdict ')
            verdict_end = weak_page.index("<h3>一分钟白话速读</h3>", verdict_start)
            verdict_html = weak_page[verdict_start:verdict_end]
            self.assertIn('<div class="ai-conclusion">', verdict_html)
            self.assertIn('<span class="conclusion-badge">核心结论</span>', verdict_html)
            self.assertNotIn("一句话核心结论", verdict_html)
            self.assertLess(verdict_html.index('class="ai-conclusion"'), verdict_html.index('class="verdict-state"'))
            self.assertLess(verdict_html.index("不是买卖点"), verdict_html.index('class="ai-conclusion"'))
            self.assertIn('class="aux-strip subtle"', verdict_html)
            self.assertIn('class="aux-strip val-strip"', verdict_html)
            self.assertIn("估值分位：", verdict_html)
            self.assertNotIn("宽度强提示", verdict_html)
            self.assertIn("宽度辅助：", verdict_html)
            self.assertIn('<div class="history-box">', verdict_html)
            self.assertNotIn(".md", verdict_html)

            # Custom AI-authored ## 核心结论 in Markdown flows straight into .ai-conclusion
            # (and strips accidental .md filename leaks).
            custom_md = fx["monitor_dir"] / "monitor-market-regime-SOX-2026-12-18(5).md"
            md_body = fx["regime_md"].read_text(encoding="utf-8")
            md_body = md_body.replace(
                "## 核心结论",
                "## 核心结论\n\n**一句话总结：** 自定义 AI 核心判断（反弹，牛市待确认，不要引用 foo.md）。\n\n- **核心锚点**：收盘未跌破作废线。\n\n## 占位旧段",
                1,
            )
            custom_md.write_text(md_body, encoding="utf-8")
            custom_out = rrh.run([
                "--report", str(custom_md),
                "--cache-root", str(fx["cache_root"]),
                "--as-of", "2026-12-18",
                "--output", str(fx["monitor_dir"] / "custom_conclusion.html"),
            ])
            custom_page = custom_out.read_text(encoding="utf-8")
            cv_start = custom_page.index('<div class="verdict ')
            cv_end = custom_page.index("<h3>一分钟白话速读</h3>", cv_start)
            cv_html = custom_page[cv_start:cv_end]
            self.assertIn("自定义 AI 核心判断（反弹，牛市待确认", cv_html)
            self.assertIn("核心锚点", cv_html)
            self.assertNotIn("foo.md", cv_html)

            # 27-cell matrix is collapsed by default (<details class="matrix-appendix"> without open)
            # Top cards sit above takeaways; valuation chart sits right under price chart;
            # NH-NL section includes concise summary data strip + chart + triggers; matrix is last.
            self.assertIn('<details class="matrix-appendix">', weak_page)
            self.assertNotIn('<details class="matrix-appendix" open', weak_page)
            self.assertIn('class="nhnl-summary"', weak_page)
            self.assertIn("当前宽度状态", weak_page)
            self.assertIn("本周新高 / 新低", weak_page)
            self.assertIn("周宽度比率", weak_page)
            self.assertIn("距关键阈值", weak_page)
            self.assertLess(weak_page.index('class="cards"'), weak_page.index('class="verdict '))
            self.assertLess(weak_page.index('class="verdict '), weak_page.index("一分钟白话速读"))
            self.assertLess(weak_page.index("一分钟白话速读"), weak_page.index("价格主图（牛熊着色 + 价位线）"))
            self.assertLess(weak_page.index("价格主图（牛熊着色 + 价位线）"), weak_page.index("估值副图"))
            self.assertLess(weak_page.index("估值副图"), weak_page.index("关键价位梯子"))
            self.assertLess(weak_page.index("关键价位梯子"), weak_page.index("宽度辅助参考（NH-NL）"))
            self.assertLess(weak_page.index("宽度辅助参考（NH-NL）"), weak_page.index("冲突规则矩阵（27 格全定义）"))
            # One-minute takeaways are rendered expanded (no <details> folding) and free of internal skill IDs
            tk_start = weak_page.index('<ol class="takeaways">')
            tk_end = weak_page.index("</ol>", tk_start)
            tk_html = weak_page[tk_start:tk_end]
            self.assertNotIn("<details", tk_html)
            self.assertIn('class="tk-head"', tk_html)
            self.assertNotIn("monitor-index-cycle", tk_html)
            self.assertNotIn("monitor-nhnl-bottom", tk_html)
            # No loud ratio meter needle inside the compact breadth card
            self.assertNotIn("meter-needle", weak_page)

            # 2) Strong signal: NDX bull × 2w P0 active -> highlighted warn strip; 1w watch -> watch-subtle
            cache_root, monitor_dir, _ = _write_ndx_bull_fixture(root / "ndx", last_ratios=[-0.25, -0.25])
            for dt_str in ("2026-12-11", "2026-12-18"):
                _write_nhnl_report(
                    monitor_dir / f"monitor-nhnl-bottom-NDX-{dt_str}.md",
                    code="NDX",
                    analysis_date=dt_str,
                    data_date=dt_str,
                    verdict_heading="P0 — 宽度转熊预警",
                    universe=101,
                )
            strong_out = rrh.run([
                "--code", "NDX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
            ])
            strong_page = strong_out.read_text(encoding="utf-8")
            self.assertIn("当前状态：牛市；内部转弱", strong_page)
            self.assertIn('class="aux-strip warn"', strong_page)
            self.assertIn("宽度强提示：", strong_page)

            watch_out = rrh.run([
                "--code", "NDX",
                "--cache-root", str(cache_root),
                "--monitor-dir", str(monitor_dir),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
                "--week-in-progress",
                "--output", str(monitor_dir / "ndx_watch.html"),
            ])
            watch_page = watch_out.read_text(encoding="utf-8")
            self.assertIn('class="aux-strip watch-subtle"', watch_page)
            self.assertNotIn("宽度强提示", watch_page)

            # 3) Bear × P1 active -> strong highlighted warn strip
            bear_cache = root / "bear" / "cache"
            bear_mon = root / "bear" / "monitor"
            _write_bear_sox_cycle(bear_cache)
            _write_nhnl_report(
                bear_mon / "monitor-nhnl-bottom-SOX-2026-12-18.md",
                code="SOX",
                analysis_date="2026-12-18",
                data_date="2026-12-18",
                verdict_heading="P1 — 宽度投降",
            )
            bear_out = rrh.run([
                "--code", "SOX",
                "--cache-root", str(bear_cache),
                "--monitor-dir", str(bear_mon),
                "--analysis-date", "2026-12-18",
                "--as-of", "2026-12-18",
            ])
            bear_page = bear_out.read_text(encoding="utf-8")
            self.assertIn("当前状态：熊市；底部观察区", bear_page)
            self.assertIn('class="aux-strip warn"', bear_page)
            self.assertIn("宽度强提示：", bear_page)


class SnapshotJsonTests(unittest.TestCase):
    def _draft(self, root: Path) -> tuple[Path, list[str]]:
        cache_root, monitor_dir, _ = _write_ndx_bull_fixture(root, last_ratios=[0.2, 0.2])
        dirs = ["--cache-root", str(cache_root), "--monitor-dir", str(monitor_dir)]
        _, md_path = br.run(["--code", "NDX", *dirs, "--analysis-date", "2026-12-18", "--as-of", "2026-12-18", "--write"])
        assert md_path is not None
        return md_path, dirs

    def _render(self, md_path: Path, dirs: list[str]) -> tuple[Path, dict]:
        out = rrh.run(["--report", str(md_path), *dirs])
        return out, json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))

    def test_snapshot_shares_stem_and_cutoffs_and_flags_script_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md_path, dirs = self._draft(Path(tmp))
            out, snap = self._render(md_path, dirs)
            inputs = br.read_report_inputs(md_path.read_text(encoding="utf-8"))
            self.assertEqual(snap["schema_version"], br.SNAPSHOT_SCHEMA_VERSION)
            self.assertEqual(br.report_inputs(snap), inputs)
            self.assertFalse(snap["conclusion"]["authored"])
            # Reload path accepts the sidecar.
            self.assertEqual(rrh.load_snapshot_json(out.with_suffix(".json"))["index"]["code"], "NDX")

    def test_rewritten_conclusion_is_authored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md_path, dirs = self._draft(Path(tmp))
            text = md_path.read_text(encoding="utf-8")
            head, tail = text.split("## 核心结论", 1)
            rest = tail[tail.index("\n## ") :]
            md_path.write_text(f"{head}## 核心结论\n\n**一句话总结：** 牛市仍在延续。\n{rest}", encoding="utf-8")
            _, snap = self._render(md_path, dirs)
            self.assertTrue(snap["conclusion"]["authored"])
            self.assertEqual(snap["conclusion"]["lines"], ["**一句话总结：** 牛市仍在延续。"])

    def test_draft_marker_survives_later_changes_to_quoted_inputs(self) -> None:
        snap = {"cycle": {}}
        text = f"<!-- regime-draft-conclusion: {br.conclusion_fingerprint(['旧初稿'])} -->"
        self.assertFalse(br.is_authored_conclusion(["旧初稿 "], snap, text))
        self.assertTrue(br.is_authored_conclusion(["改写后"], snap, text))
        self.assertFalse(br.is_authored_conclusion([], snap, text))

    def test_html_and_snapshot_always_pair_without_overwriting(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md_path, dirs = self._draft(Path(tmp))
            md_path.with_suffix(".html").write_text("old page without snapshot", encoding="utf-8")
            out, _ = self._render(md_path, dirs)
            self.assertEqual(out.name, "monitor-market-regime-NDX-2026-12-18(1).html")
            self.assertFalse(md_path.with_suffix(".json").exists())
            again, _ = self._render(md_path, dirs)
            self.assertEqual(again.name, "monitor-market-regime-NDX-2026-12-18(2).html")

    def _long_history(self, root: Path) -> list[str]:
        """Twelve years of closes, 200 breadth weeks and daily P/E, all running past the mid-week cutoff."""
        cache = root / "cache"
        days = pd.bdate_range("2014-01-01", "2026-12-18")
        level, step, closes = 4000.0, 1.0006, []
        for i in range(len(days)):
            step = 0.997 if 1200 <= i < 1320 else 1.0006  # one bear of about 30%
            level *= step
            closes.append(level)
        closes[days.get_loc(pd.Timestamp("2020-03-06"))] = float("nan")  # a Friday: the week's own point
        for folder, name, column, values in (
            ("index-cycle", "NDX-close.csv", "close", closes),
            ("index-valuation", "NDX-pe.csv", "pe", [20 + (i % 50) / 10 for i in range(len(days))]),
        ):
            path = cache / folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            rows = [f"{d.date()},{v:.2f}" for d, v in zip(days, values)]
            path.write_text("\n".join([f"date,{column}", *rows]) + "\n", encoding="utf-8")
        _write_breadth_csv(cache / "nhnl" / "nhnl_daily_NDX.csv", date(2026, 12, 18), weeks=200, n_eligible=101)
        (root / "monitor").mkdir()
        return [
            "--code", "NDX", "--cache-root", str(cache), "--monitor-dir", str(root / "monitor"),
            "--as-of", "2026-12-16", "--analysis-date", "2026-12-16",
        ]

    def test_snapshot_history_matches_the_page_cutoffs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = rrh.run(self._long_history(Path(tmp)))
            text = out.with_suffix(".json").read_text(encoding="utf-8")
            snap = json.loads(text, parse_constant=lambda name: self.fail(f"invalid JSON number {name}"))
            history = snap["history"]
            for key in ("closes", "pe", "breadth"):  # Wednesday, although every cache runs to Friday
                self.assertEqual(history[key][-1][0], "2026-12-16", key)
            self.assertEqual(history["closes"][0][0], "2016-12-16")
            self.assertGreaterEqual(history["pe"][0][0], "2016-12-16")
            for key in ("closes", "pe"):  # one point a week, about ten years of them
                weeks = [date.fromisoformat(day).isocalendar()[:2] for day, _ in history[key]]
                self.assertEqual(len(weeks), len(set(weeks)))
                self.assertAlmostEqual(len(weeks), 522, delta=3)
            self.assertEqual(len(history["breadth"]), 156)
            self.assertAlmostEqual(history["breadth"][-1][1], snap["nhnl"]["latest_ratio"], places=3)
            # Bulky, so it stays on one line and is rebuilt rather than reloaded.
            self.assertEqual(sum('"history"' in line for line in text.splitlines()), 1)
            self.assertNotIn("history", rrh.load_snapshot_json(out.with_suffix(".json")))

    def test_running_cycle_ends_at_its_extreme_even_from_clipped_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = rrh.run(self._long_history(Path(tmp)))
            snap = rrh.load_snapshot_json(out.with_suffix(".json"))
            current = snap["cycle"]["current"]
            current.update(extreme_date="2026-10-06", extreme_close=current["start_close"] * 1.5)
            leg = {"kind": current["kind"], "status": "ongoing", "start_date": current["start_date"],
                   "end_date": current["latest_date"], "start_close": current["start_close"], "end_close": current["latest_close"]}
            series = {"cycles": [leg], "prices": [], "val_points": [], "breadth_history": None}
            last = rrh.history_payload(snap, series)["cycles"][-1]
            self.assertEqual((last["end_date"], last["return_pct"]), ("2026-10-06", 50.0))

    def test_history_line_leaves_the_readings_alone(self) -> None:
        payload = {"schema_version": 1, "conclusion": {"lines": ["@@history@@", '},"history":1}']}}
        self.assertEqual(json.loads(rrh.dump_snapshot(payload, {"pe": []})), {**payload, "history": {"pe": []}})
        self.assertEqual(json.loads(rrh.dump_snapshot(payload, None)), {**payload, "history": None})

    def test_history_medians_ignore_the_running_cycle(self) -> None:
        def leg(kind: str, start: float, end: float, status: str = "completed") -> dict:
            return {
                "kind": kind, "status": status, "start_date": "2026-01-01", "end_date": "2026-02-01",
                "start_close": start, "end_close": end,
            }

        snap = {"cycle": {"data_date": "2024-02-29"}}
        series = {
            "cycles": [leg("bull", 100, 150), leg("bear", 150, 90), leg("bull", 90, 180), leg("bear", 180, 60, "ongoing")],
            "prices": [], "val_points": [], "breadth_history": None,
        }
        history = rrh.history_payload(snap, series)
        self.assertEqual(history["bull"], {"count": 2, "median_pct": 75.0})
        self.assertEqual(history["bear"], {"count": 1, "median_pct": 40.0})
        self.assertEqual((history["closes"], history["pe"], history["breadth"]), ([], [], []))
        series["cycles"] = [leg("bull", 100, 130, "ongoing")]
        self.assertEqual(rrh.history_payload(snap, series)["bear"], {"count": 0, "median_pct": None})
        self.assertIsNone(rrh.history_payload(snap, {**series, "cycles": []}))

    def test_page_hides_internal_cache_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            md_path, dirs = self._draft(Path(tmp))
            out, _ = self._render(md_path, dirs)
            self.assertNotIn("output/cache", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

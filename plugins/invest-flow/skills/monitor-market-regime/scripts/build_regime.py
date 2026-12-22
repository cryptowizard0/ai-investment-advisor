#!/usr/bin/env python3
"""Read-only index market-regime synthesis across cycle, NH-NL breadth, and valuation.

Combines outputs from:
  - monitor-index-cycle      (primary price-level bull/bear state)
  - monitor-nhnl-bottom      (auxiliary turning-point breadth prompts)
  - monitor-index-valuation  (shared 10-year valuation cache, display only)

This script never re-implements sub-skill calculations or report regexes: it
imports ``calculate_cycles``, ``build_nhnl``, ``render_nhnl_html.parse_report``,
and ``index_valuation`` directly.
"""

from __future__ import annotations

import argparse
import bisect
import json
import re
import statistics
import sys
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

SKILLS_DIR = Path(__file__).resolve().parents[2]
CYCLE_SCRIPTS_DIR = SKILLS_DIR / "monitor-index-cycle" / "scripts"
NHNL_SCRIPTS_DIR = SKILLS_DIR / "monitor-nhnl-bottom" / "scripts"
VALUATION_SCRIPTS_DIR = SKILLS_DIR / "market-data-router" / "scripts"

for _path in (CYCLE_SCRIPTS_DIR, NHNL_SCRIPTS_DIR, VALUATION_SCRIPTS_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import build_nhnl as bn  # noqa: E402
import calculate_cycles as cc  # noqa: E402
import index_valuation as iv  # noqa: E402
import render_nhnl_html as rnh  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY_PATH = SKILL_ROOT / "assets" / "index-registry.json"
DEFAULT_CACHE_ROOT = Path("output/cache/market-data")
DEFAULT_MONITOR_DIR = Path("output/monitor")
DEFAULT_VALUATION_YEARS = 10
VALUATION_MAX_STALE_DAYS = 14
MIN_NOMINAL_CONSTITUENTS = 20
SMALL_SAMPLE_UPPER = 99

NO_WARNING_NOT_SAFE = "没有预警不等于安全（历史上多数顶部没有宽度预警）"
SMALL_SAMPLE_WARNING = "宽度样本小，单只股票影响大"
CYCLICAL_WARNING = "盈利周期股提示：盈利见顶时 P/E 可能偏低、盈利见底时 P/E 可能偏高，分位存在失真可能。"
VALUATION_DISPLAY_ONLY_NOTE = "估值仅展示，单看 P/E 水平没有区分力，不调整上方牛熊结论或动作。"
UNVERIFIED_NOTE = "未验证：历史上 P3/P4 样本极少（P3 仅 1 周，P4 为 0 周），该规则尚未经过历史样本检验。"
WEEK_IN_PROGRESS_NOTE = "本周未走完，不计入两周确认。"

CYCLE_LABELS = {
    "bull": "牛市",
    "pending": "反弹（牛市待确认）",
    "bear": "熊市",
}
DEFAULT_ACTIONS = {
    "bull": "按原计划",
    "pending": "按反弹观察，控制仓位，不提前称牛市",
    "bear": "以防守为主",
}
DEFAULT_DECISION_LINES = {
    "bull": "熊市确认线",
    "pending": "作废线、转牛线 / 转牛观察日",
    "bear": "牛市确认线",
}
NHNL_STATES = ("P0", "P1", "P2", "P3", "P4", "P5", "P6", "PX", "NEUTRAL")
SHORT_STATE_NAMES = {
    "P0": "宽度转熊预警",
    "P1": "宽度投降",
    "P2": "宽度生还",
    "P3": "宽度底背离",
    "P4": "宽度战术确认",
    "P5": "宽度牛市确认",
    "P6": "宽度回调",
    "PX": "宽度判定期",
    "NEUTRAL": "宽度中性",
}
REPORT_FILE_RE_TEMPLATE = r"^{prefix}-{code}-(\d{{4}}-\d{{2}}-\d{{2}})(?:\((\d+)\))?\.md$"
REASON_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


class ScopeError(ValueError):
    """Raised when the requested symbol is outside index-regime scope."""


@dataclass(frozen=True)
class CellRule:
    relation: str  # "一致" | "无信号" | "提示"
    prompt: str | None = None
    action: str | None = None
    decision_line: str | None = None
    requires_two_weeks: bool = False
    requires_fresh_p5: bool = False
    requires_p1_reappear: bool = False
    unverified_sample: bool = False


CONFLICT_MATRIX: dict[tuple[str, str], CellRule] = {
    # bull (9)
    ("bull", "P5"): CellRule("一致"),
    ("bull", "P6"): CellRule("一致"),
    ("bull", "NEUTRAL"): CellRule("无信号"),
    ("bull", "P2"): CellRule("无信号"),
    ("bull", "P3"): CellRule("无信号"),
    ("bull", "P4"): CellRule("无信号"),
    ("bull", "PX"): CellRule("提示", "内部转弱", "暂停加仓", "熊市确认线", requires_two_weeks=True),
    ("bull", "P0"): CellRule("提示", "内部转弱", "暂停加仓", "熊市确认线", requires_two_weeks=True),
    ("bull", "P1"): CellRule("提示", "内部转弱", "暂停加仓", "熊市确认线", requires_two_weeks=False),
    # pending (9)
    ("pending", "P5"): CellRule(
        "一致", "宽度支持", "仍按待确认处理，不提前称牛市", "转牛线 / 转牛观察日", requires_fresh_p5=True
    ),
    ("pending", "P2"): CellRule("无信号"),
    ("pending", "P3"): CellRule("无信号"),
    ("pending", "P4"): CellRule("无信号"),
    ("pending", "P6"): CellRule("提示", "未获宽度支持", "不追涨", "作废线、转牛线"),
    ("pending", "NEUTRAL"): CellRule("提示", "未获宽度支持", "不追涨", "作废线、转牛线"),
    ("pending", "PX"): CellRule("提示", "未获宽度支持", "不追涨", "作废线、转牛线"),
    ("pending", "P0"): CellRule("提示", "未获宽度支持", "不追涨", "作废线、转牛线"),
    ("pending", "P1"): CellRule(
        "提示", "强冲突：再次投降", "停止买入", "作废线", requires_p1_reappear=True, requires_two_weeks=False
    ),
    # bear (9)
    ("bear", "P0"): CellRule("一致"),
    ("bear", "P6"): CellRule("无信号"),
    ("bear", "NEUTRAL"): CellRule("无信号"),
    ("bear", "PX"): CellRule("无信号"),
    ("bear", "P1"): CellRule("提示", "底部观察区", "停止追空，不抄底", "牛市确认线"),
    ("bear", "P2"): CellRule("提示", "底部观察区", "停止追空，不抄底", "牛市确认线"),
    ("bear", "P3"): CellRule(
        "提示", "可能转折", "停止追空，等价格确认", "牛市确认线",
        requires_two_weeks=True, unverified_sample=True,
    ),
    ("bear", "P4"): CellRule(
        "提示", "可能转折", "停止追空，等价格确认", "牛市确认线",
        requires_two_weeks=True, unverified_sample=True,
    ),
    ("bear", "P5"): CellRule(
        "提示", "可能转折", "停止追空，等价格确认", "牛市确认线",
        requires_two_weeks=True, requires_fresh_p5=True,
    ),
}


# --------------------------------------------------------------------------
# Step 0: Registry & scope validation
# --------------------------------------------------------------------------


def load_registry(path: Path = DEFAULT_REGISTRY_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_index(raw_code: str, registry: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate target code against index-registry.json and normalize aliases."""
    token = raw_code.strip()
    if not token:
        raise ScopeError("未提供指数代码。请传入已登记指数（如 SOX、NDX、SPX、000688）。")
    reg = registry if registry is not None else load_registry()
    folded = token.casefold()
    upper = token.upper()

    for entry in reg.get("indices", []):
        names = [entry["code"], *entry.get("aliases", [])]
        if any(str(name).strip().casefold() == folded for name in names):
            nominal = int(entry["nominal_constituents"])
            if nominal < MIN_NOMINAL_CONSTITUENTS:
                raise ScopeError(
                    f"指数 {entry['name']}（{entry['code']}）名义成分仅 {nominal} 只"
                    f"（< {MIN_NOMINAL_CONSTITUENTS} 只），样本过小，不适用大盘体检。"
                )
            warnings: list[str] = []
            if entry["type"] in ("板块", "行业"):
                scope_note = (entry.get("scope_note") or "").strip()
                warnings.append(scope_note or f"只代表{entry['type']}，不代表大盘")
            if MIN_NOMINAL_CONSTITUENTS <= nominal <= SMALL_SAMPLE_UPPER:
                warnings.append(SMALL_SAMPLE_WARNING)
            return {**entry, "scope_warnings": warnings}

    etfs = {k.strip().casefold(): (k, v) for k, v in reg.get("etf_redirects", {}).items()}
    if folded in etfs:
        etf_symbol, target = etfs[folded]
        raise ScopeError(
            f"{etf_symbol} 是 ETF，不适用大盘体检；请改用对应指数代码 {target}。"
        )

    stock_set = {
        s.strip().casefold()
        for s in (
            *reg.get("known_stocks", []),
            *bn.SOX_UNIVERSE,
            *bn.NDX_UNIVERSE,
        )
    }
    if folded in stock_set:
        raise ScopeError(
            f"{upper} 是个股，不适用大盘体检；请改用 research-* 或 chain-alpha-position-plan。"
        )

    raise ScopeError(
        f"未登记的代码 {token}：大盘体检只适用于已登记指数。"
        "请先在 plugins/invest-flow/skills/monitor-market-regime/assets/index-registry.json 中登记。"
    )


# --------------------------------------------------------------------------
# Conflict matrix & rule evaluation (pure functions)
# --------------------------------------------------------------------------


def cycle_state_from_current(current: dict[str, Any] | None) -> str:
    """Map calculate_cycles JSON ``current`` to 'bull', 'pending', or 'bear'."""
    if not current:
        raise ValueError("cycle JSON 缺少 current 状态，无法判定牛熊周期")
    kind = current.get("kind")
    stage = current.get("stage")
    if kind == "bear":
        return "bear"
    if kind == "bull":
        return "pending" if stage == "pending" else "bull"
    raise ValueError(f"未知的 cycle kind：{kind!r}")


def cycle_anchor_date(current: dict[str, Any] | None) -> date | None:
    """Anchor date for P5 freshness rule (bear: lowest close date; pending: rally start date)."""
    if not current:
        return None
    if current.get("kind") == "bear" and current.get("extreme_date"):
        return cc.parse_date(str(current["extreme_date"]))
    if current.get("kind") == "bull" and current.get("stage") == "pending" and current.get("start_date"):
        return cc.parse_date(str(current["start_date"]))
    return None


def resolve_raw_cell(
    cycle_state: str,
    nhnl_state: str,
    *,
    anchor_date: date | None = None,
    p5_trigger_date: date | None = None,
    p1_reappeared: bool | None = None,
) -> dict[str, Any]:
    """Evaluate one (cycle_state, nhnl_state) cell with Rules 2 and 3 applied."""
    key = (cycle_state, nhnl_state)
    if key not in CONFLICT_MATRIX:
        raise ValueError(f"未定义的 cycle × 宽度 组合：{key}")
    rule = CONFLICT_MATRIX[key]
    result: dict[str, Any] = {
        "cycle_state": cycle_state,
        "nhnl_state": nhnl_state,
        "relation": rule.relation,
        "prompt": rule.prompt,
        "action": rule.action,
        "decision_line": rule.decision_line,
        "requires_two_weeks": rule.requires_two_weeks,
        "requires_fresh_p5": rule.requires_fresh_p5,
        "requires_p1_reappear": rule.requires_p1_reappear,
        "unverified_sample": rule.unverified_sample,
        "filtered_reason": None,
        "filter_note": None,
    }

    if rule.requires_fresh_p5 and p5_trigger_date is not None and anchor_date is not None:
        if p5_trigger_date <= anchor_date:
            result.update({
                "relation": "无信号",
                "prompt": None,
                "action": None,
                "decision_line": None,
                "requires_two_weeks": False,
                "filtered_reason": "residual_p5",
                "filter_note": (
                    f"P5 触发周 {p5_trigger_date.isoformat()} 未晚于本轮锚点日 "
                    f"{anchor_date.isoformat()}，属上一轮残留，按无信号处理。"
                ),
            })
            return result

    if rule.requires_p1_reappear and p1_reappeared is False:
        result.update({
            "relation": "无信号",
            "prompt": None,
            "action": None,
            "decision_line": None,
            "requires_two_weeks": False,
            "filtered_reason": "continuing_p1",
            "filter_note": "本轮待确认期间尚未出现过非 P1 状态，当前 P1 为反弹起点延续，按无信号处理。",
        })
        return result

    return result


def evaluate_regime(
    cycle_state: str,
    nhnl_state: str | None,
    *,
    cycle_leg_start: str | None = None,
    anchor_date: date | None = None,
    p5_trigger_date: date | None = None,
    p1_reappeared: bool | None = None,
    prior_weeks: list[dict[str, Any]] | None = None,
    week_in_progress: bool = False,
    conflict_evaluated: bool = True,
    skip_reason: str | None = None,
) -> dict[str, Any]:
    """Apply the full conflict ruleset (Rules 1-6) for one index snapshot."""
    cycle_label = CYCLE_LABELS[cycle_state]
    base: dict[str, Any] = {
        "cycle_state": cycle_state,
        "cycle_label": cycle_label,
        "nhnl_state": nhnl_state,
        "conflict_evaluated": bool(conflict_evaluated and nhnl_state is not None),
        "skip_reason": skip_reason,
        "relation": "未判冲突",
        "status": "skipped",  # "skipped" | "none" | "watch" | "active"
        "raw_prompt": None,
        "prompt": None,
        "action": DEFAULT_ACTIONS[cycle_state],
        "decision_line": DEFAULT_DECISION_LINES[cycle_state],
        "streak_weeks": 0,
        "requires_two_weeks": False,
        "filtered_reason": None,
        "filter_note": None,
        "week_in_progress": week_in_progress,
        "week_in_progress_note": WEEK_IN_PROGRESS_NOTE if week_in_progress else None,
        "unverified": False,
        "unverified_note": None,
        "safety_note": None,
    }

    if not base["conflict_evaluated"]:
        if cycle_state == "bull":
            base["safety_note"] = NO_WARNING_NOT_SAFE
        return base

    assert nhnl_state is not None
    raw = resolve_raw_cell(
        cycle_state,
        nhnl_state,
        anchor_date=anchor_date,
        p5_trigger_date=p5_trigger_date,
        p1_reappeared=p1_reappeared,
    )
    base["relation"] = raw["relation"]
    base["raw_prompt"] = raw["prompt"]
    base["requires_two_weeks"] = raw["requires_two_weeks"]
    base["filtered_reason"] = raw["filtered_reason"]
    base["filter_note"] = raw["filter_note"]

    if raw["prompt"] is None:
        base["status"] = "none"
        if cycle_state == "bull":
            base["safety_note"] = NO_WARNING_NOT_SAFE
        return base

    # Rule 1 & Rule 6: count consecutive complete weeks matching cycle leg & raw prompt.
    streak = 0 if week_in_progress else 1
    for prev in reversed(prior_weeks or []):
        if prev.get("cycle_state") != cycle_state:
            break
        prev_leg = prev.get("cycle_leg_start")
        if cycle_leg_start is not None and prev_leg is not None and prev_leg != cycle_leg_start:
            break
        prev_raw = resolve_raw_cell(
            prev["cycle_state"],
            prev["nhnl_state"],
            anchor_date=prev.get("anchor_date"),
            p5_trigger_date=prev.get("p5_trigger_date"),
            p1_reappeared=prev.get("p1_reappeared"),
        )
        if prev_raw["prompt"] != raw["prompt"]:
            break
        streak += 1

    base["streak_weeks"] = streak
    base["decision_line"] = raw["decision_line"]

    if raw["requires_two_weeks"] and streak < 2:
        base["status"] = "watch"
        base["prompt"] = f"{raw['prompt']}（待观察）"
        base["action"] = (
            f"暂按原计划观察，尚未升级为「{raw['action']}」"
            f"（已完成 {streak}/2 个完整周确认）"
        )
    else:
        base["status"] = "active"
        base["prompt"] = raw["prompt"]
        base["action"] = raw["action"]

    if raw["unverified_sample"]:
        base["unverified"] = True
        base["unverified_note"] = UNVERIFIED_NOTE

    return base


# --------------------------------------------------------------------------
# Data loading, freshness checks, and historical week reconstruction
# --------------------------------------------------------------------------


def iso_week(day: date) -> tuple[int, int]:
    iso = day.isocalendar()
    return iso.year, iso.week


def same_iso_week(left: date, right: date) -> bool:
    return iso_week(left) == iso_week(right)


def friday_of_week(day: date) -> date:
    return day + timedelta(days=(4 - day.weekday()))


def previous_business_day(day: date) -> date:
    candidate = day - timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return candidate


def detect_week_in_progress(
    data_date: date,
    analysis_date: date,
    override: bool | None = None,
) -> bool:
    if override is not None:
        return override
    # Data date before Friday while analysis runs on or before that week's Friday.
    return data_date.weekday() < 4 and analysis_date <= friday_of_week(data_date)


def _find_latest_report(
    monitor_dir: Path,
    prefix: str,
    code: str,
    *,
    max_date: date | None = None,
    match_week_of: date | None = None,
) -> Path | None:
    if not monitor_dir.is_dir():
        return None
    pattern = re.compile(REPORT_FILE_RE_TEMPLATE.format(prefix=re.escape(prefix), code=re.escape(code)))
    candidates: list[tuple[date, int, Path]] = []
    for path in monitor_dir.iterdir():
        if not path.is_file():
            continue
        match = pattern.match(path.name)
        if not match:
            continue
        rep_date = cc.parse_date(match.group(1))
        rev = int(match.group(2)) if match.group(2) else 0
        if max_date is not None and rep_date > max_date:
            continue
        if match_week_of is not None:
            # Prefer report whose parsed data_date (or filename date) lies in the target week.
            if not same_iso_week(rep_date, match_week_of):
                continue
        candidates.append((rep_date, rev, path))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def _extract_p5_trigger_date(breadth: pd.DataFrame, reasons: list[str] | None = None) -> date | None:
    if breadth is not None and not breadth.empty and "weekly_ratio" in breadth.columns:
        weekly = breadth["weekly_ratio"].dropna().resample("W-FRI").last().dropna()
        if len(weekly):
            recent = weekly.iloc[-4:]
            hits = recent[recent >= bn.RATIO_BULL_CONFIRM]
            if len(hits):
                return hits.index[-1].date()
    for reason in reasons or []:
        if "确认线" in reason:
            match = REASON_DATE_RE.search(reason)
            if match:
                return cc.parse_date(match.group(1))
    return None


def _load_cycle(
    code: str,
    cache_root: Path,
    cycles_json_path: Path | None,
    close_file_path: Path | None,
    as_of: date | None,
    expected_latest: date,
) -> dict[str, Any]:
    json_path = cycles_json_path or (cache_root / "index-cycle" / f"{code}-cycles.json")
    close_path = close_file_path or (cache_root / "index-cycle" / f"{code}-close.csv")
    prices: list[cc.PricePoint] = []
    if close_path.exists():
        prices = cc.load_prices(close_path, as_of=as_of)

    source_path: str
    if json_path.exists():
        data = json.loads(json_path.read_text(encoding="utf-8"))
        source_path = str(json_path)
        current = data.get("current")
        # If --as-of is earlier than the cached JSON cutoff, recompute from close CSV.
        if as_of is not None and current and cc.parse_date(str(current["latest_date"])) > as_of:
            if not prices:
                raise ValueError(
                    f"{json_path} 数据截至 {current['latest_date']} 晚于 --as-of {as_of}，"
                    f"且缺少 {close_path} 可用于截断重算。"
                )
            data = cc.detect(prices, guard_days=cc.DEFAULT_GUARD_DAYS).to_dict()
            source_path = str(close_path)
    elif prices:
        data = cc.detect(prices, guard_days=cc.DEFAULT_GUARD_DAYS).to_dict()
        source_path = str(close_path)
    else:
        raise FileNotFoundError(
            f"缺少周期数据：{json_path} 与 {close_path} 均不存在。"
            "请先运行 monitor-index-cycle 生成缓存。"
        )

    current = data.get("current")
    cycle_state = cycle_state_from_current(current)
    data_date = cc.parse_date(str(current["latest_date"]))
    fresh = data_date >= expected_latest
    return {
        "cycle_state": cycle_state,
        "cycle_label": CYCLE_LABELS[cycle_state],
        "current": current,
        "params": data.get("params", {}),
        "data_date": data_date,
        "source": source_path,
        "freshness": "最新" if fresh else "过期",
        "freshness_note": "" if fresh else f"晚于截止日的最新交易日应为 {expected_latest.isoformat()}，请重跑 monitor-index-cycle",
        "prices": prices,
        "close_source": str(close_path) if close_path.exists() else None,
        "leg_start": str(current.get("start_date") or ""),
        "anchor_date": cycle_anchor_date(current),
    }


def extract_pending_odds(bull_report_path: Path | None) -> str | None:
    """Quote the probability / valuation-cell prose from monitor-index-cycle's bull report."""
    if bull_report_path is None or not bull_report_path.exists():
        return None
    text = bull_report_path.read_text(encoding="utf-8")
    sections: dict[str, list[str]] = {}
    current_head = None
    for line in text.splitlines():
        if line.startswith("## "):
            current_head = line[3:].strip()
            sections[current_head] = []
        elif current_head is not None:
            sections[current_head].append(line)
    target = next(
        (lines for head, lines in sections.items() if "能否升级为牛市" in head or "当前反弹" in head),
        None,
    )
    if not target:
        return None
    kept = [
        line.strip()
        for line in target
        if line.strip() and not line.strip().startswith("|")
    ]
    return "\n".join(kept) if kept else None


def _load_nhnl(
    code: str,
    cache_root: Path,
    monitor_dir: Path,
    cycle_date: date,
    cycle_info: dict[str, Any],
    *,
    nhnl_csv_path: Path | None,
    nhnl_report_path: Path | None,
    prev_nhnl_report_path: Path | None,
    analysis_date: date,
    week_in_progress_override: bool | None,
) -> dict[str, Any]:
    csv_path = nhnl_csv_path or (cache_root / "nhnl" / f"nhnl_daily_{code}.csv")
    report_path = nhnl_report_path
    if report_path is None:
        report_path = _find_latest_report(
            monitor_dir, "monitor-nhnl-bottom", code, max_date=analysis_date + timedelta(days=2)
        )

    daily: pd.DataFrame | None = None
    if csv_path.exists():
        daily = pd.read_csv(csv_path, index_col=0, parse_dates=True)
        daily = daily.sort_index()
        daily = daily.loc[: cycle_date.isoformat()]
        if "weekly_ratio" in daily.columns:
            daily = daily.dropna(subset=["weekly_ratio"])
        if daily.empty:
            daily = None

    parsed_report: dict[str, Any] | None = None
    if report_path is not None and report_path.exists():
        parsed_report = rnh.parse_report(report_path.read_text(encoding="utf-8"))

    if daily is None and parsed_report is None:
        return {
            "available": False,
            "freshness": "无数据",
            "conflict_evaluated": False,
            "skip_reason": "缺少宽度数据（未找到 nhnl_daily CSV 与 nhnl 报告）",
            "source": "—",
            "data_date": None,
            "script_state": None,
            "reviewed_state": None,
            "override_mismatch": False,
            "triggers": [],
            "n_universe": None,
            "latest_ratio": None,
            "latest_nh": None,
            "latest_nl": None,
            "p5_trigger_date": None,
            "p1_reappeared": None,
            "prior_weeks": [],
            "week_in_progress": False,
        }

    report_date: date | None = None
    if parsed_report and parsed_report.get("data_date"):
        report_date = cc.parse_date(parsed_report["data_date"])
    csv_date: date | None = daily.index[-1].date() if daily is not None else None

    # Use report date when report matches/is newer than CSV; otherwise CSV date.
    if parsed_report and report_date is not None:
        nhnl_date = report_date
        source = str(report_path)
    else:
        nhnl_date = csv_date
        source = str(csv_path)

    if nhnl_date is None:
        raise ValueError("宽度数据缺少有效截止日期")

    same_week = same_iso_week(nhnl_date, cycle_date)
    week_in_progress = detect_week_in_progress(nhnl_date, analysis_date, week_in_progress_override)

    # Determine script state and reviewed state via render_nhnl_html.parse_report() when present.
    csv_class: dict[str, Any] | None = None
    if daily is not None:
        idx_series = (
            daily["index_close"].dropna()
            if "index_close" in daily.columns and daily["index_close"].notna().any()
            else None
        )
        csv_class = bn.classify(daily, idx_series)

    if parsed_report is not None:
        reviewed_state = parsed_report["state"]
        script_state = parsed_report["nominal_state"] or parsed_report["state"]
        triggers = parsed_report.get("triggers", [])
        n_universe = parsed_report.get("universe")
    else:
        assert csv_class is not None
        reviewed_state = csv_class["state"]
        script_state = csv_class["state"]
        triggers = []
        n_universe = int(daily["n_eligible"].max()) if daily is not None and "n_eligible" in daily.columns else None

    p5_trigger_date = _extract_p5_trigger_date(
        daily,
        csv_class.get("reasons") if csv_class else None,
    )

    latest_ratio = latest_nh = latest_nl = None
    weekly_fridays: list[date] = []
    if daily is not None:
        weekly_df = rnh.weekly_frame(daily)
        if not weekly_df.empty:
            latest_row = weekly_df.iloc[-1]
            latest_ratio = float(latest_row["ratio"])
            latest_nh = int(latest_row["nh"])
            latest_nl = int(latest_row["nl"])
            weekly_fridays = [ts.date() for ts in weekly_df.index]

    # Reconstruct prior completed weeks for Rule 1 (two-week confirm) & Rule 3 (reappeared P1).
    prior_weeks: list[dict[str, Any]] = []
    p1_reappeared: bool | None = None
    prev_report_override: tuple[date, str] | None = None
    if prev_nhnl_report_path is not None and prev_nhnl_report_path.exists():
        prev_parsed = rnh.parse_report(prev_nhnl_report_path.read_text(encoding="utf-8"))
        if prev_parsed.get("data_date"):
            prev_report_override = (cc.parse_date(prev_parsed["data_date"]), prev_parsed["state"])

    if daily is not None and same_week:
        current_week_key = iso_week(nhnl_date)
        prior_fridays = [d for d in weekly_fridays if iso_week(d) < current_week_key]
        prices = cycle_info.get("prices") or []
        leg_start_date = (
            cc.parse_date(cycle_info["leg_start"])
            if cycle_info.get("leg_start")
            else None
        )
        # Walk back up to 12 prior complete weeks (covers any pending leg and 2-week confirm).
        selected_prior = prior_fridays[-12:]
        if cycle_info["cycle_state"] == "pending" and leg_start_date is not None:
            # Ensure we inspect all weeks since the pending leg started to check P1 reappearance.
            leg_fridays = [d for d in prior_fridays if d >= leg_start_date]
            if len(leg_fridays) > len(selected_prior):
                selected_prior = leg_fridays

        seen_non_p1_in_pending = False
        for fri in selected_prior:
            sub_daily = daily.loc[: fri.isoformat()]
            sub_idx = (
                sub_daily["index_close"].dropna()
                if "index_close" in sub_daily.columns and sub_daily["index_close"].notna().any()
                else None
            )
            sub_class = bn.classify(sub_daily, sub_idx)
            w_state = sub_class["state"]
            if prev_report_override is not None and same_iso_week(prev_report_override[0], fri):
                w_state = prev_report_override[1]
            elif prev_nhnl_report_path is None:
                auto_prev = _find_latest_report(
                    monitor_dir, "monitor-nhnl-bottom", code, match_week_of=fri
                )
                if auto_prev is not None and auto_prev != report_path:
                    auto_parsed = rnh.parse_report(auto_prev.read_text(encoding="utf-8"))
                    w_state = auto_parsed["state"]

            w_p5_date = _extract_p5_trigger_date(sub_daily, sub_class.get("reasons"))
            w_cycle_state = cycle_info["cycle_state"]
            w_leg_start: str | None = cycle_info["leg_start"] or None
            w_anchor: date | None = cycle_info["anchor_date"]
            if prices:
                sub_prices = [p for p in prices if p.date <= fri]
                if len(sub_prices) >= 2:
                    sub_res = cc.detect(sub_prices, guard_days=cc.DEFAULT_GUARD_DAYS)
                    if sub_res.current is not None:
                        w_cur = sub_res.current.to_dict()
                        w_cycle_state = cycle_state_from_current(w_cur)
                        w_leg_start = str(w_cur.get("start_date") or "")
                        w_anchor = cycle_anchor_date(w_cur)

            w_reappeared: bool | None = None
            if (
                w_cycle_state == "pending"
                and cycle_info["cycle_state"] == "pending"
                and w_leg_start == cycle_info["leg_start"]
            ):
                if w_state != "P1":
                    seen_non_p1_in_pending = True
                    w_reappeared = False
                else:
                    w_reappeared = seen_non_p1_in_pending

            prior_weeks.append({
                "week_end": fri.isoformat(),
                "cycle_state": w_cycle_state,
                "cycle_leg_start": w_leg_start,
                "anchor_date": w_anchor,
                "nhnl_state": w_state,
                "p5_trigger_date": w_p5_date,
                "p1_reappeared": w_reappeared,
            })

        if cycle_info["cycle_state"] == "pending":
            p1_reappeared = seen_non_p1_in_pending

    return {
        "available": True,
        "freshness": "最新" if same_week else "过期",
        "conflict_evaluated": same_week,
        "skip_reason": (
            None
            if same_week
            else (
                f"宽度数据截至 {nhnl_date.isoformat()}（ISO 周 {iso_week(nhnl_date)}）"
                f"与周期数据 {cycle_date.isoformat()}（ISO 周 {iso_week(cycle_date)}）不在同一周，"
                "不判冲突，请重跑 monitor-nhnl-bottom"
            )
        ),
        "source": source,
        "csv_source": str(csv_path) if csv_path.exists() else None,
        "report_source": str(report_path) if report_path and report_path.exists() else None,
        "data_date": nhnl_date,
        "script_state": script_state,
        "reviewed_state": reviewed_state,
        "override_mismatch": script_state != reviewed_state,
        "triggers": triggers,
        "n_universe": n_universe,
        "latest_ratio": latest_ratio,
        "latest_nh": latest_nh,
        "latest_nl": latest_nl,
        "p5_trigger_date": p5_trigger_date,
        "p1_reappeared": p1_reappeared,
        "prior_weeks": prior_weeks,
        "week_in_progress": week_in_progress,
    }


def _close_on_or_before(prices: list[cc.PricePoint], target: date) -> float | None:
    if not prices:
        return None
    dates = [p.date for p in prices]
    idx = bisect.bisect_right(dates, target) - 1
    if idx < 0:
        return None
    return prices[idx].close


def _load_valuation(
    entry: dict[str, Any],
    cache_root: Path,
    cycle_date: date,
    prices: list[cc.PricePoint],
    valuation_file: Path | None,
    years: int = DEFAULT_VALUATION_YEARS,
) -> dict[str, Any]:
    val_code = str(entry.get("valuation_code") or entry["code"]).upper()
    path = valuation_file or (cache_root / "index-valuation" / f"{val_code}-pe.csv")
    if not path.exists():
        return {
            "available": False,
            "freshness": "无数据",
            "source": str(path),
            "data_date": None,
            "cyclical_earnings": bool(entry.get("cyclical_earnings")),
            "cyclical_note": CYCLICAL_WARNING if entry.get("cyclical_earnings") else None,
            "latest_pe": None,
            "percentile": None,
            "window_label": f"{years} 年",
            "quantiles": None,
            "obs_close": None,
            "ladder_levels": [],
        }

    series = iv.load_series(path, as_of=cycle_date)
    latest = series.latest(cycle_date)
    if latest is None:
        return {
            "available": False,
            "freshness": "无数据",
            "source": str(path),
            "data_date": None,
            "cyclical_earnings": bool(entry.get("cyclical_earnings")),
            "cyclical_note": CYCLICAL_WARNING if entry.get("cyclical_earnings") else None,
            "latest_pe": None,
            "percentile": None,
            "window_label": f"{years} 年",
            "quantiles": None,
            "obs_close": None,
            "ladder_levels": [],
        }

    obs_date, obs_pe = latest
    ranked = iv.windowed_percentile(obs_pe, series, obs_date, years, include_end=True)
    w_label = iv.window_label(years, ranked)
    _, win_vals = iv.window_values(series, obs_date, years, include_end=True)
    meta = iv.meta_for_series_file(path)
    meta_desc = iv.describe_source(meta, "pe")
    stale_days = (cycle_date - obs_date).days
    freshness = "最新" if stale_days <= VALUATION_MAX_STALE_DAYS else "过期"
    freshness_note = "" if freshness == "最新" else f"估值观测距 cycle 截止日已 {stale_days} 天（> {VALUATION_MAX_STALE_DAYS} 天），仍展示"

    obs_close = _close_on_or_before(prices, obs_date)
    quantiles: dict[str, float] | None = None
    ladder_levels: list[dict[str, Any]] = []
    if len(win_vals) >= iv.MIN_OBSERVATIONS:
        q25, q50, q75 = statistics.quantiles(win_vals, n=4)
        quantiles = {"p25": q25, "p50": q50, "p75": q75}
        if obs_close is not None and obs_pe > 0:
            for label, q_pe in (("25% 分位", q25), ("50% 分位", q50), ("75% 分位", q75)):
                ladder_levels.append({
                    "label": f"估值 {w_label} {label}（P/E {q_pe:.1f}x）",
                    "level": obs_close * q_pe / obs_pe,
                    "kind": "估值",
                    "meaning": "假设盈利不变",
                })

    return {
        "available": True,
        "freshness": freshness,
        "freshness_note": freshness_note,
        "source": str(path),
        "meta_description": meta_desc,
        "data_date": obs_date,
        "latest_pe": obs_pe,
        "percentile": ranked.percentile if ranked else None,
        "observations": ranked.observations if ranked else len(win_vals),
        "window_label": w_label,
        "window_start": ranked.window_start.isoformat() if ranked else None,
        "truncated": ranked.truncated if ranked else False,
        "cyclical_earnings": bool(entry.get("cyclical_earnings")),
        "cyclical_note": CYCLICAL_WARNING if entry.get("cyclical_earnings") else None,
        "quantiles": quantiles,
        "obs_close": obs_close,
        "ladder_levels": ladder_levels,
    }


def build_price_ladder(
    current: dict[str, Any],
    valuation: dict[str, Any],
) -> tuple[list[dict[str, Any]], str | None]:
    """Assemble descending price levels from active cycle lines + 10y valuation quantiles."""
    latest_close = float(current["latest_close"])
    rows: list[dict[str, Any]] = [
        {
            "label": f"最新收盘（{current['latest_date']}）",
            "level": latest_close,
            "kind": "现价",
            "meaning": "当前基准点位",
            "is_latest": True,
        }
    ]
    kind = current.get("kind")
    stage = current.get("stage")
    settle_date: str | None = None
    if kind == "bull" and stage == "pending":
        if current.get("settle_line") is not None:
            rows.append({
                "label": "转牛线",
                "level": float(current["settle_line"]),
                "kind": "cycle",
                "meaning": "收盘超过即确认升级为新牛市",
                "is_latest": False,
            })
        if current.get("void_line") is not None:
            rows.append({
                "label": "作废线",
                "level": float(current["void_line"]),
                "kind": "cycle",
                "meaning": "收盘跌破即反弹作废，前一轮熊市延续",
                "is_latest": False,
            })
        rows.append({
            "label": "熊市确认线",
            "level": float(current["reverse_line"]),
            "kind": "cycle",
            "meaning": "较本轮最高收盘跌满 20% 确认新熊市",
            "is_latest": False,
        })
        settle_date = current.get("settle_date")
    elif kind == "bull":
        rows.append({
            "label": "熊市确认线",
            "level": float(current["reverse_line"]),
            "kind": "cycle",
            "meaning": "较本轮最高收盘跌满 20% 确认熊市",
            "is_latest": False,
        })
    else:
        rows.append({
            "label": "牛市确认线",
            "level": float(current["reverse_line"]),
            "kind": "cycle",
            "meaning": "较本轮最低收盘涨满 20% 确认进入反弹（牛市待确认）",
            "is_latest": False,
        })

    for item in valuation.get("ladder_levels", []):
        rows.append({**item, "is_latest": False})

    for row in rows:
        row["distance_pct"] = (row["level"] / latest_close - 1.0) * 100.0 if latest_close else 0.0

    rows.sort(key=lambda r: (r["level"], 1 if r["is_latest"] else 0), reverse=True)
    return rows, settle_date


def _format_pct(value: float) -> str:
    return f"{value:+.1f}%".replace("-", "−")


def build_snapshot(
    raw_code: str,
    *,
    cache_root: Path = DEFAULT_CACHE_ROOT,
    monitor_dir: Path = DEFAULT_MONITOR_DIR,
    registry_path: Path = DEFAULT_REGISTRY_PATH,
    analysis_date: date | None = None,
    as_of: date | None = None,
    latest_trading_day: date | None = None,
    cycles_json: Path | None = None,
    close_file: Path | None = None,
    cycle_bull_report: Path | None = None,
    nhnl_csv: Path | None = None,
    nhnl_report: Path | None = None,
    prev_nhnl_report: Path | None = None,
    valuation_file: Path | None = None,
    week_in_progress: bool | None = None,
) -> dict[str, Any]:
    """Build a complete structured regime snapshot for one registered index."""
    registry = load_registry(registry_path)
    entry = resolve_index(raw_code, registry)
    code = entry["code"]
    today = analysis_date or as_of or date.today()
    expected_latest = latest_trading_day or as_of or previous_business_day(today)

    cycle_info = _load_cycle(code, cache_root, cycles_json, close_file, as_of, expected_latest)
    cycle_date = cycle_info["data_date"]

    bull_report = cycle_bull_report or _find_latest_report(
        monitor_dir, "monitor-index-cycle-bull", code, max_date=today + timedelta(days=2)
    )
    pending_odds = (
        extract_pending_odds(bull_report)
        if cycle_info["cycle_state"] == "pending"
        else None
    )

    nhnl_info = _load_nhnl(
        code,
        cache_root,
        monitor_dir,
        cycle_date,
        cycle_info,
        nhnl_csv_path=nhnl_csv,
        nhnl_report_path=nhnl_report,
        prev_nhnl_report_path=prev_nhnl_report,
        analysis_date=today,
        week_in_progress_override=week_in_progress,
    )

    val_info = _load_valuation(
        entry, cache_root, cycle_date, cycle_info["prices"], valuation_file, DEFAULT_VALUATION_YEARS
    )

    regime = evaluate_regime(
        cycle_info["cycle_state"],
        nhnl_info["reviewed_state"],
        cycle_leg_start=cycle_info["leg_start"] or None,
        anchor_date=cycle_info["anchor_date"],
        p5_trigger_date=nhnl_info["p5_trigger_date"],
        p1_reappeared=nhnl_info["p1_reappeared"],
        prior_weeks=nhnl_info["prior_weeks"],
        week_in_progress=nhnl_info["week_in_progress"],
        conflict_evaluated=nhnl_info["conflict_evaluated"],
        skip_reason=nhnl_info["skip_reason"],
    )

    # When script state and human-reviewed state differ, evaluate script state too.
    script_same_conclusion: bool | None = None
    script_regime: dict[str, Any] | None = None
    if nhnl_info["available"] and nhnl_info["override_mismatch"] and nhnl_info["conflict_evaluated"]:
        script_regime = evaluate_regime(
            cycle_info["cycle_state"],
            nhnl_info["script_state"],
            cycle_leg_start=cycle_info["leg_start"] or None,
            anchor_date=cycle_info["anchor_date"],
            p5_trigger_date=nhnl_info["p5_trigger_date"],
            p1_reappeared=nhnl_info["p1_reappeared"],
            prior_weeks=nhnl_info["prior_weeks"],
            week_in_progress=nhnl_info["week_in_progress"],
            conflict_evaluated=True,
        )
        script_same_conclusion = (
            script_regime["prompt"] == regime["prompt"]
            and script_regime["action"] == regime["action"]
        )

    ladder, settle_date = build_price_ladder(cycle_info["current"], val_info)

    nhnl_non_price_triggers: list[str] = []
    if nhnl_info["n_universe"]:
        eq = bn.abs_thresholds(nhnl_info["n_universe"])
        nhnl_non_price_triggers.append(
            f"阈值折算（{nhnl_info['n_universe']} 只）：投降线 {bn.RATIO_CAPITULATION:+.3f}（约 {eq['capitulation']:.0f} 家次）"
            f" / 宽度确认线 +{bn.RATIO_BULL_CONFIRM:.3f}（约 +{eq['bull_confirm']:.0f} 家次）"
        )
    for trig in nhnl_info["triggers"]:
        nhnl_non_price_triggers.append(f"{trig['label']}：{trig['text']}")

    return {
        "analysis_date": today.isoformat(),
        "index": {k: v for k, v in entry.items()},
        "title": f"{entry['name']}（{code}）大盘体检：{regime['cycle_label']}（{today.isoformat()}）",
        "cycle": {
            "state": cycle_info["cycle_state"],
            "label": cycle_info["cycle_label"],
            "data_date": cycle_date.isoformat(),
            "source": cycle_info["source"],
            "freshness": cycle_info["freshness"],
            "freshness_note": cycle_info["freshness_note"],
            "current": cycle_info["current"],
            "bull_report": str(bull_report) if bull_report and bull_report.exists() else None,
            "pending_odds": pending_odds,
        },
        "nhnl": {
            "available": nhnl_info["available"],
            "data_date": nhnl_info["data_date"].isoformat() if nhnl_info["data_date"] else None,
            "source": nhnl_info["source"],
            "freshness": nhnl_info["freshness"],
            "conflict_evaluated": nhnl_info["conflict_evaluated"],
            "skip_reason": nhnl_info["skip_reason"],
            "script_state": nhnl_info["script_state"],
            "reviewed_state": nhnl_info["reviewed_state"],
            "override_mismatch": nhnl_info["override_mismatch"],
            "script_same_conclusion": script_same_conclusion,
            "script_prompt": script_regime["prompt"] if script_regime else None,
            "latest_ratio": nhnl_info["latest_ratio"],
            "latest_nh": nhnl_info["latest_nh"],
            "latest_nl": nhnl_info["latest_nl"],
            "n_universe": nhnl_info["n_universe"],
            "p5_trigger_date": nhnl_info["p5_trigger_date"].isoformat() if nhnl_info["p5_trigger_date"] else None,
            "week_in_progress": nhnl_info["week_in_progress"],
            "non_price_triggers": nhnl_non_price_triggers,
        },
        "valuation": {
            "available": val_info["available"],
            "data_date": val_info["data_date"].isoformat() if val_info["data_date"] else None,
            "source": val_info["source"],
            "meta_description": val_info.get("meta_description"),
            "freshness": val_info["freshness"],
            "freshness_note": val_info.get("freshness_note", ""),
            "latest_pe": val_info["latest_pe"],
            "percentile": val_info["percentile"],
            "window_label": val_info["window_label"],
            "window_start": val_info.get("window_start"),
            "observations": val_info.get("observations"),
            "cyclical_earnings": val_info["cyclical_earnings"],
            "cyclical_note": val_info["cyclical_note"],
            "display_only_note": VALUATION_DISPLAY_ONLY_NOTE,
        },
        "regime": regime,
        "ladder": ladder,
        "settle_date": settle_date,
    }


def _short_cycle_cell(snap: dict[str, Any]) -> str:
    cur = snap["cycle"]["current"]
    label = snap["cycle"]["label"]
    if snap["cycle"]["state"] == "pending":
        days = (cc.parse_date(snap["cycle"]["data_date"]) - cc.parse_date(cur["start_date"])).days
        return f"{label} 第 {days} 天"
    return label


def _short_breadth_cell(nhnl: dict[str, Any]) -> str:
    if not nhnl["available"]:
        return "无数据"
    if nhnl["override_mismatch"]:
        return f"脚本 {nhnl['script_state']} / 复核 {nhnl['reviewed_state']}"
    return str(nhnl["reviewed_state"])


def _short_prompt_cell(snap: dict[str, Any]) -> str:
    regime = snap["regime"]
    nhnl = snap["nhnl"]
    if not regime["conflict_evaluated"]:
        return "未判冲突（" + ("无数据" if not nhnl["available"] else "跨周过期") + "）"
    if regime["prompt"]:
        extra = "（两种状态结论相同）" if nhnl.get("script_same_conclusion") else ""
        unv = "（未验证）" if regime["unverified"] else ""
        return f"{regime['prompt']}{unv}{extra}"
    return "无信号，不构成冲突"


def _short_action_cell(snap: dict[str, Any]) -> str:
    regime = snap["regime"]
    cur = snap["cycle"]["current"]
    latest = float(cur["latest_close"])
    parts = [regime["action"]]
    if snap["cycle"]["state"] == "pending":
        v = float(cur["void_line"])
        s = float(cur["settle_line"])
        parts.append(
            f"作废线 {v:,.2f}（{_format_pct((v / latest - 1) * 100)}），"
            f"转牛线 {s:,.2f}（{_format_pct((s / latest - 1) * 100)}）"
        )
    elif snap["cycle"]["state"] == "bull":
        r = float(cur["reverse_line"])
        parts.append(f"熊市确认线 {r:,.2f}（{_format_pct((r / latest - 1) * 100)}）")
        if regime.get("safety_note"):
            parts.append("没有预警不等于安全")
    else:
        r = float(cur["reverse_line"])
        parts.append(f"牛市确认线 {r:,.2f}（{_format_pct((r / latest - 1) * 100)}）")
    return "；".join(parts)


def render_markdown(snap: dict[str, Any], comparisons: list[dict[str, Any]] | None = None) -> str:
    idx = snap["index"]
    cyc = snap["cycle"]
    nhnl = snap["nhnl"]
    val = snap["valuation"]
    reg = snap["regime"]
    cur = cyc["current"]
    latest_close = float(cur["latest_close"])

    lines: list[str] = [
        f"# {snap['title']}",
        "",
        f"> **分析日期：{snap['analysis_date']}；行情数据截至：{cyc['data_date']}。**",
        "",
        "## 适用范围",
        "",
        f"- 标的：{idx['name']}（标准代码 `{idx['code']}`），类型：{idx['type']}，名义成分数：{idx['nominal_constituents']} 只。",
    ]
    if idx["scope_warnings"]:
        for warning in idx["scope_warnings"]:
            lines.append(f"- **范围提示：{warning}**")
    else:
        lines.append("- 宽基指数，完整适用。")

    # Section 1: plain-language summary (3-5 bullets)
    lines += ["", "## 一分钟白话速读", ""]
    lines.append(
        f"1. **周期定性：{reg['cycle_label']}。** "
        f"最新收盘 {latest_close:,.2f}（{cyc['data_date']}），完全以 `monitor-index-cycle` 判定为准，不被宽度或估值改写。"
    )
    if not nhnl["available"]:
        b_summary = "当前没有宽度数据，不判冲突。"
    elif not nhnl["conflict_evaluated"]:
        b_summary = f"宽度数据过期（{nhnl['skip_reason']}），不判冲突。"
    elif nhnl["override_mismatch"]:
        same_text = "两种状态结论相同。" if nhnl["script_same_conclusion"] else "按复核状态判断。"
        b_summary = (
            f"脚本判定 {nhnl['script_state']}、人工复核 {nhnl['reviewed_state']}，"
            f"当前提示：{reg['prompt'] or '无信号'}。{same_text}"
        )
    else:
        b_summary = f"宽度状态 {nhnl['reviewed_state']}，当前提示：{reg['prompt'] or '无信号'}。"
    lines.append(f"2. **宽度提示：{reg['prompt'] or '无信号/未判冲突'}。** {b_summary}")
    action_detail = f"裁决线：{reg['decision_line']}。"
    if reg.get("safety_note"):
        action_detail += reg["safety_note"] + "。"
    if reg.get("week_in_progress_note"):
        action_detail += reg["week_in_progress_note"]
    lines.append(f"3. **按规矩：{reg['action']}。** {action_detail}")
    if val["available"]:
        pct_text = f"{val['percentile']:.1f}%" if val["percentile"] is not None else "样本不足"
        val_head = f"估值 TTM P/E {val['latest_pe']:.1f} 倍（{val['window_label']}分位 {pct_text}）。"
        val_tail = "仅展示，不改变结论或动作。"
        if val["cyclical_note"]:
            val_tail += " " + val["cyclical_note"]
        lines.append(f"4. **{val_head}** {val_tail}")
    else:
        lines.append("4. **估值暂无缓存数据。** 估值仅展示，不影响结论或动作。")

    # Section 2: stage card
    pending_odds_cell = (
        "见下方引用（直接引用 cycle 报告，宽度不修正）"
        if cyc["state"] == "pending" and cyc["pending_odds"]
        else ("待补充（未找到 cycle 牛市报告中的结局概率段落）" if cyc["state"] == "pending" else "—（仅待确认阶段显示）")
    )
    prompt_cell = reg["prompt"] or ("未判冲突" if not reg["conflict_evaluated"] else "无")
    if reg["unverified"]:
        prompt_cell += "（**未验证**）"
    lines += [
        "",
        "## 阶段卡",
        "",
        "| 字段 | 结论 |",
        "|---|---|",
        f"| cycle 状态（定牛熊） | {reg['cycle_label']} |",
        f"| 拐点提示 | {prompt_cell} |",
        f"| 动作 | {reg['action']} |",
        f"| 裁决线 | {reg['decision_line']} |",
        f"| 反弹结局概率（仅待确认） | {pending_odds_cell} |",
    ]
    if reg.get("safety_note"):
        lines += ["", f"> {reg['safety_note']}"]
    if reg.get("week_in_progress_note"):
        lines += ["", f"> 进行中周提示：{reg['week_in_progress_note']}"]
    if cyc["state"] == "pending" and cyc["pending_odds"]:
        lines += ["", "**cycle 报告原始结局概率与估值格（直接引用，未受宽度修正）：**", ""]
        for odds_line in cyc["pending_odds"].splitlines():
            lines.append(f"> {odds_line}")

    # Section 3: 3D reading card
    cyc_fresh = cyc["freshness"] + (f"（{cyc['freshness_note']}）" if cyc["freshness_note"] else "")
    if not nhnl["available"]:
        nhnl_val_cell = "无数据"
        nhnl_date_cell = "—"
        nhnl_fresh_cell = "无数据（不判冲突）"
    else:
        ratio_str = f"，周比率 {nhnl['latest_ratio']:+.3f}".replace("-", "−") if nhnl["latest_ratio"] is not None else ""
        nhnl_val_cell = (
            f"脚本：{nhnl['script_state']}（{SHORT_STATE_NAMES[nhnl['script_state']]}）；"
            f"复核：{nhnl['reviewed_state']}（{SHORT_STATE_NAMES[nhnl['reviewed_state']]}）{ratio_str}"
        )
        nhnl_date_cell = nhnl["data_date"] or "—"
        nhnl_fresh_cell = nhnl["freshness"]
        if not nhnl["conflict_evaluated"]:
            nhnl_fresh_cell += "（不判冲突，提示重跑）"
        elif nhnl["week_in_progress"]:
            nhnl_fresh_cell += "（本周未走完）"

    if val["available"]:
        pct_text = f"{val['percentile']:.1f}%" if val["percentile"] is not None else "样本不足"
        val_cell = f"TTM P/E {val['latest_pe']:.1f}x（{val['window_label']}分位 {pct_text}）"
        val_date_cell = val["data_date"] or "—"
        val_fresh_cell = val["freshness"] + (f"（{val['freshness_note']}）" if val["freshness_note"] else "")
    else:
        val_cell = "无数据"
        val_date_cell = "—"
        val_fresh_cell = "无数据"

    lines += [
        "",
        "## 三维读数卡",
        "",
        "| 维度 | 结论 / 读数 | 来源文件 | 数据日期 | 新鲜度 |",
        "|---|---|---|---|---|",
        f"| 周期（`monitor-index-cycle`） | {_short_cycle_cell(snap)} | `{cyc['source']}` | {cyc['data_date']} | {cyc_fresh} |",
        f"| 宽度（`monitor-nhnl-bottom`） | {nhnl_val_cell} | `{nhnl['source']}` | {nhnl_date_cell} | {nhnl_fresh_cell} |",
        f"| 估值（`monitor-index-valuation` 共用缓存） | {val_cell} | `{val['source']}` | {val_date_cell} | {val_fresh_cell} |",
        "",
        f"- {VALUATION_DISPLAY_ONLY_NOTE}",
    ]
    if val["cyclical_note"]:
        lines.append(f"- {val['cyclical_note']}")

    # Section 4: conflict explanation (included whenever prompt / watch / filter / mismatch / skip applies)
    has_conflict_section = bool(
        reg["prompt"]
        or reg["filter_note"]
        or nhnl["override_mismatch"]
        or not reg["conflict_evaluated"]
        or reg["week_in_progress"]
    )
    if has_conflict_section:
        lines += ["", "## 冲突解读", ""]
        if not reg["conflict_evaluated"]:
            lines.append(f"- 未判冲突：{nhnl['skip_reason']}。")
        else:
            lines.append(f"- 规则格：`{reg['cycle_label']}` × `{nhnl['reviewed_state']}` → 关系「{reg['relation']}」。")
            if nhnl["override_mismatch"]:
                comp = "两种状态结论相同。" if nhnl["script_same_conclusion"] else f"脚本状态对应提示为「{nhnl['script_prompt'] or '无信号'}」，以人工复核结果为准。"
                lines.append(
                    f"- 状态差异：脚本机械判定 `{nhnl['script_state']}`，人工复核为 `{nhnl['reviewed_state']}`；"
                    f"已按人工复核状态判断。{comp}"
                )
            if reg["filter_note"]:
                lines.append(f"- 过滤说明：{reg['filter_note']}")
            if reg["prompt"]:
                streak_note = (
                    f"（已完成连续 {reg['streak_weeks']} 个完整周确认）"
                    if reg["requires_two_weeks"]
                    else "（当周生效）"
                )
                lines.append(f"- 提示与动作：**{reg['prompt']}**{streak_note} → **{reg['action']}**；裁决线：**{reg['decision_line']}**。")
            if reg["unverified_note"]:
                lines.append(f"- 样本提醒：{reg['unverified_note']}")
            if reg["week_in_progress_note"]:
                lines.append(f"- 进行中周：{reg['week_in_progress_note']}")

    # Section 5: key price level ladder
    lines += [
        "",
        "## 关键价位梯子",
        "",
        "| 点位 | 较最新收盘 | 维度 | 含义 / 触发后果 |",
        "|--:|--:|---|---|",
    ]
    for row in snap["ladder"]:
        dist = "—" if row["is_latest"] else _format_pct(row["distance_pct"])
        label = f"**{row['label']}**" if row["is_latest"] else row["label"]
        lines.append(f"| {row['level']:,.2f} | {dist} | {row['kind']} | {label}：{row['meaning']} |")

    if snap["settle_date"]:
        lines += ["", f"- 转牛观察日：`{snap['settle_date']}`（此后再创本轮新高也确认升级为新牛市）"]
    lines.append("- 估值分位点位公式：`P/E 观测日收盘 × 目标分位 P/E ÷ 观测 P/E`（假设盈利不变）。")
    lines.append("- NH-NL 非点位触发条件：")
    if nhnl["non_price_triggers"]:
        for item in nhnl["non_price_triggers"]:
            lines.append(f"  - {item}")
    else:
        lines.append("  - 暂无宽度触发器数据。")

    # Section 6: next review conditions
    lines += ["", "## 下次复查条件", ""]
    if cyc["state"] == "pending":
        lines.append(
            f"- 价格收盘跌破作废线 {float(cur['void_line']):,.2f}、突破转牛线 {float(cur['settle_line']):,.2f}，"
            f"或到达转牛观察日 `{cur['settle_date']}` 后再创新高。"
        )
    else:
        label = "熊市确认线" if cyc["state"] == "bull" else "牛市确认线"
        lines.append(f"- 价格收盘触及{label} {float(cur['reverse_line']):,.2f}。")
    if reg["status"] == "watch":
        lines.append("- 本周收盘后重跑宽度，核对是否完成连续 2 个完整周确认。")
    if cyc["freshness"] != "最新":
        lines.append("- `monitor-index-cycle` 数据过期，重跑更新后重新汇总。")
    if nhnl["freshness"] != "最新":
        lines.append("- `monitor-nhnl-bottom` 数据过期或缺失，补齐同周宽度报告后重新汇总。")
    lines.append("- 每月或估值显著变动时刷新 `output/cache/market-data/index-valuation/`。")

    # Section 7: optional multi-index comparison
    if comparisons:
        lines += [
            "",
            "## 多指数对照",
            "",
            "| 指数 | cycle | 宽度 | 拐点提示 | 动作与裁决线 |",
            "|---|---|---|---|---|",
        ]
        for item in [snap, *comparisons]:
            i_idx = item["index"]
            name = i_idx["code"]
            if i_idx["type"] in ("板块", "行业") and i_idx.get("scope_note"):
                name = f"{name}（{i_idx['scope_note'].split('，')[0]}）"
            lines.append(
                f"| {name} | {_short_cycle_cell(item)} | {_short_breadth_cell(item['nhnl'])} "
                f"| {_short_prompt_cell(item)} | {_short_action_cell(item)} |"
            )

    # Section 8: disclaimer
    lines += [
        "",
        "## 免责声明",
        "",
        "本报告为公开数据的客观汇总与规则提示，不构成投资建议。不输出置信度打分；估值与宽度均不改写 `monitor-index-cycle` 的价格牛熊判定。",
        "",
    ]
    return "\n".join(lines)


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    suffix_num = 1
    while True:
        candidate = path.with_name(f"{path.stem}({suffix_num}){path.suffix}")
        if not candidate.exists():
            return candidate
        suffix_num += 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--code", required=True, help="index code or registered alias (e.g. SOX, NDX, STAR50)")
    parser.add_argument("--compare", action="append", default=[], help="extra index code(s) for Section 7 table")
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY_PATH)
    parser.add_argument("--cache-root", type=Path, default=DEFAULT_CACHE_ROOT)
    parser.add_argument("--monitor-dir", type=Path, default=DEFAULT_MONITOR_DIR)
    parser.add_argument("--analysis-date", type=cc.parse_date)
    parser.add_argument("--as-of", type=cc.parse_date)
    parser.add_argument("--latest-trading-day", type=cc.parse_date)
    parser.add_argument("--cycles-json", type=Path)
    parser.add_argument("--close-file", type=Path)
    parser.add_argument("--cycle-bull-report", type=Path)
    parser.add_argument("--nhnl-csv", type=Path)
    parser.add_argument("--nhnl-report", type=Path)
    parser.add_argument("--prev-nhnl-report", type=Path)
    parser.add_argument("--valuation-file", type=Path)
    week_group = parser.add_mutually_exclusive_group()
    week_group.add_argument("--week-in-progress", action="store_true")
    week_group.add_argument("--week-complete", action="store_true")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--output", type=Path, help="explicit output file path (non-overwriting)")
    parser.add_argument("--write", action="store_true", help="write to output/monitor/monitor-market-regime-{CODE}-{YYYY-MM-DD}.md")
    return parser


def run(argv: list[str] | None = None) -> tuple[str, Path | None]:
    args = build_parser().parse_args(argv)
    week_override: bool | None = None
    if args.week_in_progress:
        week_override = True
    elif args.week_complete:
        week_override = False

    snap = build_snapshot(
        args.code,
        cache_root=args.cache_root,
        monitor_dir=args.monitor_dir,
        registry_path=args.registry,
        analysis_date=args.analysis_date,
        as_of=args.as_of,
        latest_trading_day=args.latest_trading_day,
        cycles_json=args.cycles_json,
        close_file=args.close_file,
        cycle_bull_report=args.cycle_bull_report,
        nhnl_csv=args.nhnl_csv,
        nhnl_report=args.nhnl_report,
        prev_nhnl_report=args.prev_nhnl_report,
        valuation_file=args.valuation_file,
        week_in_progress=week_override,
    )
    comparisons = [
        build_snapshot(
            cmp_code,
            cache_root=args.cache_root,
            monitor_dir=args.monitor_dir,
            registry_path=args.registry,
            analysis_date=args.analysis_date,
            as_of=args.as_of,
            latest_trading_day=args.latest_trading_day,
            week_in_progress=week_override,
        )
        for cmp_code in args.compare
    ]

    if args.format == "json":
        payload: dict[str, Any] = dict(snap)
        if comparisons:
            payload["comparisons"] = comparisons
        rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    else:
        rendered = render_markdown(snap, comparisons)

    out_path: Path | None = None
    if args.output or args.write:
        suffix = ".json" if args.format == "json" else ".md"
        default_out = (
            args.monitor_dir
            / f"monitor-market-regime-{snap['index']['code']}-{snap['analysis_date']}{suffix}"
        )
        out_path = unique_path(args.output or default_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")

    return rendered, out_path


def main(argv: list[str] | None = None) -> int:
    try:
        rendered, out_path = run(argv)
    except (ScopeError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if out_path is not None:
        print(str(out_path))
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

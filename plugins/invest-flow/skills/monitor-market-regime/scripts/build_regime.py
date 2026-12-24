#!/usr/bin/env python3
"""Read-only index market-regime synthesis across cycle, NH-NL breadth, and valuation.

Combines outputs from:
  - monitor-index-cycle      (primary price-level bull/bear state)
  - monitor-nhnl-bottom      (auxiliary turning-point breadth prompts)
  - monitor-index-valuation  (shared 10-year valuation cache, display only)

Reuses ``calculate_cycles``, ``build_nhnl``, ``render_nhnl_html``, and
``index_valuation`` directly without duplicating sub-skill logic or regexes.
"""

from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import re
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
import cache_paths  # noqa: E402
import index_valuation as iv  # noqa: E402
import render_nhnl_html as rnh  # noqa: E402

SKILL_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY_PATH = SKILL_ROOT / "assets" / "index-registry.json"
DEFAULT_CACHE_ROOT = cache_paths.cache_root()
DEFAULT_MONITOR_DIR = Path("output/monitor")
DEFAULT_VALUATION_YEARS = 10
VALUATION_MAX_STALE_DAYS = 14
MIN_NOMINAL_CONSTITUENTS = 20
SMALL_SAMPLE_UPPER = 99
SNAPSHOT_SCHEMA_VERSION = 1
US_INDEX_CODES = frozenset({"SOX", "NDX", "SPX", "DJI"})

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

# Reused directly from render_nhnl_html (single source of truth).
NHNL_STATES = tuple(rnh.STATE_ORDER)
SHORT_STATE_NAMES = rnh.STATE_SHORT
unique_path = rnh.unique_path

# Structured prompt codes (avoid using display prose as machine keys).
PROMPT_INTERNAL_WEAKNESS = "INTERNAL_WEAKNESS"
PROMPT_BREADTH_SUPPORT = "BREADTH_SUPPORT"
PROMPT_NO_BREADTH_SUPPORT = "NO_BREADTH_SUPPORT"
PROMPT_REAPPEARED_CAPITULATION = "REAPPEARED_CAPITULATION"
PROMPT_BOTTOM_WATCH = "BOTTOM_WATCH"
PROMPT_POSSIBLE_TURN = "POSSIBLE_TURN"

PROMPT_CATEGORIES = (
    ("bull", PROMPT_INTERNAL_WEAKNESS),
    ("pending", PROMPT_BREADTH_SUPPORT),
    ("pending", PROMPT_NO_BREADTH_SUPPORT),
    ("pending", PROMPT_REAPPEARED_CAPITULATION),
    ("bear", PROMPT_BOTTOM_WATCH),
    ("bear", PROMPT_POSSIBLE_TURN),
)
PROMPT_DISPLAY = {
    ("bull", PROMPT_INTERNAL_WEAKNESS): "牛市 × 内部转弱",
    ("pending", PROMPT_BREADTH_SUPPORT): "待确认 × 宽度支持",
    ("pending", PROMPT_NO_BREADTH_SUPPORT): "待确认 × 未获宽度支持",
    ("pending", PROMPT_REAPPEARED_CAPITULATION): "待确认 × 再次投降",
    ("bear", PROMPT_BOTTOM_WATCH): "熊市 × 底部观察区",
    ("bear", PROMPT_POSSIBLE_TURN): "熊市 × 可能转折",
}

REPORT_FILE_RE_TEMPLATE = r"^{prefix}-{code}-(\d{{4}}-\d{{2}}-\d{{2}})(?:\((\d+)\))?\.md$"
REASON_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
CYCLE_DATA_DATE_RE = re.compile(r"数据截至[：:]?\s*(\d{4}-\d{2}-\d{2})")
CYCLE_ANALYSIS_DATE_RE = re.compile(r"分析日期[：:]\s*(\d{4}-\d{2}-\d{2})")
CYCLE_TABLE_RE = re.compile(r"<!--\s*cycle-table:start\s*-->(.*?)<!--\s*cycle-table:end\s*-->", re.S)
REPORT_INPUTS_RE = re.compile(r"<!--\s*regime-inputs:\s*(\{.*?\})\s*-->")
DRAFT_CONCLUSION_RE = re.compile(r"<!--\s*regime-draft-conclusion:\s*([0-9a-f]{64})\s*-->")


class ScopeError(ValueError):
    """Raised when the requested symbol is outside index-regime scope."""


@dataclass(frozen=True)
class CellRule:
    relation: str  # "一致" | "无信号" | "提示"
    prompt_code: str | None = None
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
    ("bull", "PX"): CellRule("提示", PROMPT_INTERNAL_WEAKNESS, "内部转弱", "暂停加仓", "熊市确认线", requires_two_weeks=True),
    ("bull", "P0"): CellRule("提示", PROMPT_INTERNAL_WEAKNESS, "内部转弱", "暂停加仓", "熊市确认线", requires_two_weeks=True),
    ("bull", "P1"): CellRule("提示", PROMPT_INTERNAL_WEAKNESS, "内部转弱", "暂停加仓", "熊市确认线", requires_two_weeks=False),
    # pending (9)
    ("pending", "P5"): CellRule(
        "一致", PROMPT_BREADTH_SUPPORT, "宽度支持", "仍按待确认处理，不提前称牛市", "转牛线 / 转牛观察日", requires_fresh_p5=True
    ),
    ("pending", "P2"): CellRule("无信号"),
    ("pending", "P3"): CellRule("无信号"),
    ("pending", "P4"): CellRule("无信号"),
    ("pending", "P6"): CellRule("提示", PROMPT_NO_BREADTH_SUPPORT, "未获宽度支持", "不追涨", "作废线、转牛线"),
    ("pending", "NEUTRAL"): CellRule("提示", PROMPT_NO_BREADTH_SUPPORT, "未获宽度支持", "不追涨", "作废线、转牛线"),
    ("pending", "PX"): CellRule("提示", PROMPT_NO_BREADTH_SUPPORT, "未获宽度支持", "不追涨", "作废线、转牛线"),
    ("pending", "P0"): CellRule("提示", PROMPT_NO_BREADTH_SUPPORT, "未获宽度支持", "不追涨", "作废线、转牛线"),
    ("pending", "P1"): CellRule(
        "提示", PROMPT_REAPPEARED_CAPITULATION, "强冲突：再次投降", "停止买入", "作废线",
        requires_p1_reappear=True, requires_two_weeks=False,
    ),
    # bear (9)
    ("bear", "P0"): CellRule("一致"),
    ("bear", "P6"): CellRule("无信号"),
    ("bear", "NEUTRAL"): CellRule("无信号"),
    ("bear", "PX"): CellRule("无信号"),
    ("bear", "P1"): CellRule("提示", PROMPT_BOTTOM_WATCH, "底部观察区", "停止追空", "牛市确认线"),
    ("bear", "P2"): CellRule("提示", PROMPT_BOTTOM_WATCH, "底部观察区", "停止追空", "牛市确认线"),
    ("bear", "P3"): CellRule(
        "提示", PROMPT_POSSIBLE_TURN, "可能转折", "停止追空，等价格确认", "牛市确认线",
        requires_two_weeks=True, unverified_sample=True,
    ),
    ("bear", "P4"): CellRule(
        "提示", PROMPT_POSSIBLE_TURN, "可能转折", "停止追空，等价格确认", "牛市确认线",
        requires_two_weeks=True, unverified_sample=True,
    ),
    ("bear", "P5"): CellRule(
        "提示", PROMPT_POSSIBLE_TURN, "可能转折", "停止追空，等价格确认", "牛市确认线",
        requires_two_weeks=True, requires_fresh_p5=True,
    ),
}


# --------------------------------------------------------------------------
# Step 0: Registry & scope validation
# --------------------------------------------------------------------------


def load_registry(path: Path = DEFAULT_REGISTRY_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def is_us_market_index(entry: dict[str, Any]) -> bool:
    market = str(entry.get("market") or "").strip().upper()
    if market:
        return market == "US"
    code = str(entry.get("code") or "").upper()
    yahoo = str(entry.get("yahoo_symbol") or "")
    return code in US_INDEX_CODES or yahoo.startswith("^")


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
                    f"（< {MIN_NOMINAL_CONSTITUENTS} 只），样本过小，不适用周期判断。"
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
            f"{etf_symbol} 是 ETF，不适用周期判断；请改用对应指数代码 {target}。"
        )

    stock_set = {
        s.strip().casefold()
        for s in (
            *reg.get("known_stocks", []),
            *(ticker for preset in bn.PRESETS.values() for ticker in preset["tickers"]),
        )
    }
    if folded in stock_set:
        raise ScopeError(
            f"{upper} 是个股，不适用周期判断；请改用 research-* 或 chain-alpha-position-plan。"
        )

    raise ScopeError(
        f"未登记的代码 {token}：周期判断只适用于已登记指数（不支持个股、ETF 和自定义小篮子）。"
        "若为个股请改用 research-* 或 chain-alpha-position-plan；"
        "若为 ETF 请改用其跟踪的指数；"
        f"若确为名义成分 ≥ {MIN_NOMINAL_CONSTITUENTS} 只的指数，请先在 "
        "plugins/invest-flow/skills/monitor-market-regime/assets/index-registry.json 中登记。"
    )


# --------------------------------------------------------------------------
# Shared rule helpers & 27-cell conflict matrix
# --------------------------------------------------------------------------


def update_pending_p1_tracker(seen_non_p1: bool, nhnl_state: str) -> tuple[bool, bool]:
    """Shared Rule 3 tracker: returns ``(new_seen_non_p1, p1_reappeared)``."""
    if nhnl_state != "P1":
        return True, False
    return seen_non_p1, seen_non_p1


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
    """Evaluate one (cycle_state, nhnl_state) cell with Rules 2 and 3 strictly enforced."""
    key = (cycle_state, nhnl_state)
    if key not in CONFLICT_MATRIX:
        raise ValueError(f"未定义的 cycle × 宽度 组合：{key}")
    rule = CONFLICT_MATRIX[key]
    result: dict[str, Any] = {
        "cycle_state": cycle_state,
        "nhnl_state": nhnl_state,
        "relation": rule.relation,
        "prompt_code": rule.prompt_code,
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

    if rule.requires_fresh_p5:
        if p5_trigger_date is None or anchor_date is None:
            result.update({
                "relation": "无信号",
                "prompt_code": None,
                "prompt": None,
                "action": None,
                "decision_line": None,
                "requires_two_weeks": False,
                "filtered_reason": "missing_p5_evidence",
                "filter_note": "缺少宽度 CSV 或 P5 触发周日期，无法验证是否为本轮新确认 P5，暂按无信号处理（请补齐 nhnl_daily CSV 后重跑）。",
            })
            return result
        if p5_trigger_date <= anchor_date:
            result.update({
                "relation": "无信号",
                "prompt_code": None,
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

    if rule.requires_p1_reappear:
        if p1_reappeared is None:
            result.update({
                "relation": "无信号",
                "prompt_code": None,
                "prompt": None,
                "action": None,
                "decision_line": None,
                "requires_two_weeks": False,
                "filtered_reason": "missing_p1_history",
                "filter_note": "缺少宽度 CSV 或本轮待确认期间历史周状态，无法确认是否为「再现 P1」，暂按无信号处理（请补齐 nhnl_daily CSV 后重跑）。",
            })
            return result
        if p1_reappeared is False:
            result.update({
                "relation": "无信号",
                "prompt_code": None,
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
    current_week_date: date | None = None,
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
        "raw_prompt_code": None,
        "prompt_code": None,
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
    base["raw_prompt_code"] = raw["prompt_code"]
    base["raw_prompt"] = raw["prompt"]
    base["requires_two_weeks"] = raw["requires_two_weeks"]
    base["filtered_reason"] = raw["filtered_reason"]
    base["filter_note"] = raw["filter_note"]

    if raw["prompt"] is None:
        base["status"] = "none"
        if cycle_state == "bull":
            base["safety_note"] = NO_WARNING_NOT_SAFE
        return base

    streak = 0 if week_in_progress else 1
    expected_prev_monday = (
        monday_of_week(current_week_date) - timedelta(days=7)
        if current_week_date is not None
        else None
    )
    for prev in reversed(prior_weeks or []):
        if prev.get("week_complete") is False:
            break
        prev_end = prev.get("week_end")
        if prev_end:
            prev_mon = monday_of_week(cc.parse_date(str(prev_end)))
            if expected_prev_monday is not None and prev_mon != expected_prev_monday:
                break
            expected_prev_monday = prev_mon - timedelta(days=7)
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
        if prev_raw["prompt_code"] != raw["prompt_code"]:
            break
        streak += 1

    base["streak_weeks"] = streak
    base["decision_line"] = raw["decision_line"]
    base["prompt_code"] = raw["prompt_code"]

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
# Trading calendar, ISO week alignment, and in-progress detection
# --------------------------------------------------------------------------


def iso_week(day: date) -> tuple[int, int]:
    iso = day.isocalendar()
    return iso.year, iso.week


def same_iso_week(left: date, right: date) -> bool:
    return iso_week(left) == iso_week(right)


def monday_of_week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def breadth_week_cutoff(cycle_date: date, cap: date | None = None) -> date:
    """Latest breadth date usable alongside ``cycle_date``: its ISO-week Friday, capped by ``cap``."""
    friday = friday_of_week(cycle_date)
    return min(friday, cap) if cap is not None else friday


def friday_of_week(day: date) -> date:
    return day + timedelta(days=(4 - day.weekday()))


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        last = date(year, 12, 31)
    else:
        last = date(year, month + 1, 1) - timedelta(days=1)
    offset = (last.weekday() - weekday) % 7
    return last - timedelta(days=offset)


def _easter_sunday(year: int) -> date:
    """Anonymous Gregorian algorithm for Easter Sunday (used for Good Friday)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = ((h + ell - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed_holiday(day: date) -> date:
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _us_market_holidays(year: int) -> set[date]:
    """Standard NYSE/Nasdaq full-day market holidays observed in ``year``."""
    holidays = {
        _nth_weekday(year, 1, 0, 3),        # MLK Day
        _nth_weekday(year, 2, 0, 3),        # Presidents' Day
        _easter_sunday(year) - timedelta(days=2),  # Good Friday
        _last_weekday(year, 5, 0),          # Memorial Day
        _observed_holiday(date(year, 7, 4)),  # Independence Day
        _nth_weekday(year, 9, 0, 1),        # Labor Day
        _nth_weekday(year, 11, 3, 4),       # Thanksgiving Day
        _observed_holiday(date(year, 12, 25)),  # Christmas Day
    }
    # On NYSE/Nasdaq, New Year's Day falling on Saturday is NOT observed on prior Dec 31.
    ny = date(year, 1, 1)
    if ny.weekday() < 5:
        holidays.add(ny)
    elif ny.weekday() == 6:
        holidays.add(date(year, 1, 2))
    if year >= 2022:
        holidays.add(_observed_holiday(date(year, 6, 19)))  # Juneteenth
    return holidays


def is_trading_day(day: date, is_us_market: bool = True) -> bool:
    if day.weekday() >= 5:
        return False
    if is_us_market and day in _us_market_holidays(day.year):
        return False
    return True


def most_recent_trading_day(day: date, is_us_market: bool = True) -> date:
    candidate = day
    while not is_trading_day(candidate, is_us_market):
        candidate -= timedelta(days=1)
    return candidate


def previous_trading_day(day: date, is_us_market: bool = True) -> date:
    return most_recent_trading_day(day - timedelta(days=1), is_us_market)


def last_trading_day_of_week(day: date, is_us_market: bool = True) -> date:
    candidate = friday_of_week(day)
    while candidate.weekday() >= 0 and not is_trading_day(candidate, is_us_market):
        candidate -= timedelta(days=1)
    return candidate


def detect_week_in_progress(
    data_date: date,
    analysis_date: date,
    *,
    cycle_date: date | None = None,
    prices: list[cc.PricePoint] | None = None,
    is_us_market: bool = True,
    override: bool | None = None,
) -> bool:
    """Return True if ``data_date`` does not yet cover its ISO week's final session."""
    if override is not None:
        return override
    if cycle_date is not None and same_iso_week(cycle_date, data_date) and cycle_date > data_date:
        return True
    if prices:
        wk = iso_week(data_date)
        if any(iso_week(p.date) == wk and p.date > data_date for p in prices):
            return True
    week_last_td = last_trading_day_of_week(data_date, is_us_market)
    if data_date < week_last_td:
        return True
    # For non-US markets without a holiday calendar, keep weekday < Friday conservative
    # when analysis runs before the week ends.
    if not is_us_market and data_date.weekday() < 4 and analysis_date <= friday_of_week(data_date):
        return True
    return False


# --------------------------------------------------------------------------
# Sub-skill loaders (cycle, week-indexed NH-NL, valuation)
# --------------------------------------------------------------------------


def _extract_p5_trigger_date(breadth: pd.DataFrame | None, reasons: list[str] | None = None) -> date | None:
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
        "freshness_note": "" if fresh else f"最新完整交易日应为 {expected_latest.isoformat()}，请重跑 monitor-index-cycle",
        "prices": prices,
        "close_source": str(close_path) if close_path.exists() else None,
        "leg_start": str(current.get("start_date") or ""),
        "anchor_date": cycle_anchor_date(current),
    }


def _inspect_cycle_bull_report(path: Path) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    data_match = CYCLE_DATA_DATE_RE.search(text)
    analysis_match = CYCLE_ANALYSIS_DATE_RE.search(text)
    rep_date = cc.parse_date(data_match.group(1)) if data_match else (
        cc.parse_date(analysis_match.group(1)) if analysis_match else None
    )
    leg_start_in_table: str | None = None
    tbl = CYCLE_TABLE_RE.search(text)
    if tbl:
        for line in tbl.group(1).splitlines():
            stripped = line.strip()
            if stripped.startswith("|") and any(k in stripped for k in ("本轮", "至今", "进行中")):
                cells = [c.strip().replace("**", "") for c in stripped.strip("|").split("|")]
                if len(cells) >= 2:
                    d_match = REASON_DATE_RE.search(cells[1])
                    if d_match:
                        leg_start_in_table = d_match.group(1)
    odds_text = extract_pending_odds(path)
    return {
        "path": path,
        "data_date": rep_date,
        "leg_start": leg_start_in_table,
        "odds_text": odds_text,
    }


def _find_cycle_bull_report(
    monitor_dir: Path,
    code: str,
    cycle_date: date,
    leg_start: str,
    explicit_path: Path | None,
) -> tuple[dict[str, Any] | None, str | None]:
    """Return a bull report belonging to the current pending leg, or (None, note)."""
    leg_start_date = cc.parse_date(leg_start) if leg_start else None

    def _matches_leg(info: dict[str, Any]) -> bool:
        if info["odds_text"] is None:
            return False
        rep_date = info["data_date"]
        if rep_date is None or rep_date > cycle_date:
            return False
        if leg_start_date is not None and rep_date < leg_start_date:
            return False
        if leg_start and info["leg_start"] and info["leg_start"] != leg_start:
            return False
        return True

    if explicit_path is not None:
        info = _inspect_cycle_bull_report(explicit_path)
        if info is None:
            return None, f"无法读取指定的 cycle 牛市报告：{explicit_path}"
        if not _matches_leg(info):
            rep_d = info["data_date"].isoformat() if info["data_date"] else "未知日期"
            return None, f"已忽略非本轮反弹的 cycle 牛市报告 {explicit_path.name}（数据截至 {rep_d}）"
        return info, None

    if not monitor_dir.is_dir():
        return None, None
    pattern = re.compile(REPORT_FILE_RE_TEMPLATE.format(prefix="monitor-index-cycle-bull", code=re.escape(code)))
    candidates: list[tuple[date, date, int, dict[str, Any]]] = []
    skipped_old: list[tuple[date, str]] = []
    for path in monitor_dir.iterdir():
        if not path.is_file():
            continue
        match = pattern.match(path.name)
        if not match:
            continue
        file_date = cc.parse_date(match.group(1))
        rev = int(match.group(2)) if match.group(2) else 0
        info = _inspect_cycle_bull_report(path)
        if info is None or info["odds_text"] is None:
            continue
        if _matches_leg(info):
            candidates.append((info["data_date"], file_date, rev, info))
        elif info["data_date"] is not None and leg_start_date is not None and info["data_date"] < leg_start_date:
            skipped_old.append((info["data_date"], path.name))

    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return candidates[0][3], None
    if skipped_old:
        skipped_old.sort(reverse=True)
        return None, f"已忽略上一轮反弹的 cycle 牛市报告 {skipped_old[0][1]}（数据截至 {skipped_old[0][0].isoformat()}）"
    return None, None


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


def _extract_report_p5_date(text: str) -> date | None:
    in_verdict = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_verdict = "状态判定" in line
            continue
        if in_verdict and "确认线" in line:
            match = REASON_DATE_RE.search(line)
            if match:
                return cc.parse_date(match.group(1))
    return None


def _parse_nhnl_report_file(
    path: Path,
    *,
    file_date: date,
    rev: int,
    explicit: bool,
    strict: bool,
) -> dict[str, Any] | None:
    try:
        text = path.read_text(encoding="utf-8")
        parsed = rnh.parse_report(text)
    except (OSError, UnicodeDecodeError, ValueError):
        if strict:
            raise
        return None
    raw_data_date = parsed.get("data_date") or parsed.get("analysis_date")
    data_date = cc.parse_date(raw_data_date) if raw_data_date else file_date
    return {
        "path": path,
        "file_date": file_date,
        "rev": rev,
        "explicit": explicit,
        "data_date": data_date,
        "week_key": iso_week(data_date),
        "reviewed_state": parsed["state"],
        "script_state": parsed["nominal_state"] or parsed["state"],
        "triggers": parsed.get("triggers", []),
        "universe": parsed.get("universe"),
        "p5_trigger_date": _extract_report_p5_date(text),
    }


def _index_nhnl_reports_by_week(
    monitor_dir: Path,
    code: str,
    cycle_date: date,
    *,
    explicit_report: Path | None,
    explicit_prev_report: Path | None,
) -> tuple[dict[tuple[int, int], dict[str, Any]], list[str]]:
    """Index NH-NL reports strictly by their parsed ``data_date`` ISO week."""
    by_week: dict[tuple[int, int], dict[str, Any]] = {}
    ignored_notes: list[str] = []

    def _put(item: dict[str, Any]) -> None:
        wk = item["week_key"]
        existing = by_week.get(wk)
        if existing is None:
            by_week[wk] = item
            return
        new_rank = (1 if item["explicit"] else 0, item["data_date"], item["file_date"], item["rev"])
        old_rank = (1 if existing["explicit"] else 0, existing["data_date"], existing["file_date"], existing["rev"])
        if new_rank >= old_rank:
            by_week[wk] = item

    if monitor_dir.is_dir():
        pattern = re.compile(REPORT_FILE_RE_TEMPLATE.format(prefix="monitor-nhnl-bottom", code=re.escape(code)))
        for path in sorted(monitor_dir.iterdir()):
            if not path.is_file():
                continue
            match = pattern.match(path.name)
            if not match:
                continue
            f_date = cc.parse_date(match.group(1))
            rev = int(match.group(2)) if match.group(2) else 0
            if explicit_report is not None and path.resolve() == explicit_report.resolve():
                continue
            if explicit_prev_report is not None and path.resolve() == explicit_prev_report.resolve():
                continue
            parsed = _parse_nhnl_report_file(path, file_date=f_date, rev=rev, explicit=False, strict=False)
            if parsed is None:
                ignored_notes.append(f"已跳过旧格式或无法解析的宽度报告：{path.name}")
                continue
            if parsed["data_date"] > cycle_date:
                continue
            _put(parsed)

    for exp in (explicit_report, explicit_prev_report):
        if exp is not None:
            match = re.search(r"(\d{4}-\d{2}-\d{2})", exp.name)
            f_date = cc.parse_date(match.group(1)) if match else cycle_date
            parsed = _parse_nhnl_report_file(exp, file_date=f_date, rev=0, explicit=True, strict=True)
            assert parsed is not None
            _put(parsed)

    return by_week, ignored_notes


def _csv_rows_for_week(daily: pd.DataFrame | None, week_key: tuple[int, int]) -> pd.DataFrame | None:
    if daily is None or daily.empty:
        return None
    mask = [iso_week(ts.date()) == week_key for ts in daily.index]
    sub = daily.loc[mask]
    return sub if not sub.empty else None


def _select_week_nhnl_source(
    week_key: tuple[int, int],
    daily: pd.DataFrame | None,
    reports_by_week: dict[tuple[int, int], dict[str, Any]],
) -> dict[str, Any] | None:
    """Pick the fresher source inside one ISO week; ties keep the human-reviewed report."""
    csv_week = _csv_rows_for_week(daily, week_key)
    csv_date = csv_week.index[-1].date() if csv_week is not None else None
    report = reports_by_week.get(week_key)
    rep_date = report["data_date"] if report is not None else None

    if csv_date is None and rep_date is None:
        return None
    if rep_date is not None and (csv_date is None or rep_date >= csv_date):
        return {
            "kind": "report",
            "data_date": rep_date,
            "week_key": week_key,
            "report": report,
            "csv_date": csv_date,
        }
    return {
        "kind": "csv",
        "data_date": csv_date,
        "week_key": week_key,
        "report": None,
        "superseded_report": report,
        "csv_date": csv_date,
    }


def _classify_csv_upto(daily: pd.DataFrame, cutoff: date) -> tuple[dict[str, Any], date | None]:
    sub = daily.loc[: cutoff.isoformat()]
    idx_series = (
        sub["index_close"].dropna()
        if "index_close" in sub.columns and sub["index_close"].notna().any()
        else None
    )
    cls = bn.classify(sub, idx_series)
    return cls, _extract_p5_trigger_date(sub, cls.get("reasons"))


def _reconstruct_prior_weeks(
    current_week_key: tuple[int, int],
    daily: pd.DataFrame | None,
    reports_by_week: dict[tuple[int, int], dict[str, Any]],
    cycle_info: dict[str, Any],
    *,
    is_us_market: bool,
    analysis_date: date,
) -> tuple[list[dict[str, Any]], bool | None, list[str]]:
    """Build ordered prior weekly snapshots for Rules 1 and 3."""
    csv_week_keys: set[tuple[int, int]] = set()
    if daily is not None and not daily.empty:
        weekly_df = rnh.weekly_frame(daily)
        csv_week_keys = {iso_week(ts.date()) for ts in weekly_df.index if iso_week(ts.date()) < current_week_key}

    report_week_keys = {wk for wk in reports_by_week if wk < current_week_key}
    all_prior_keys = sorted(csv_week_keys | report_week_keys)
    leg_start_str = cycle_info.get("leg_start") or ""
    leg_start_date = cc.parse_date(leg_start_str) if leg_start_str else None

    selected_keys = all_prior_keys[-12:]
    if cycle_info["cycle_state"] == "pending" and leg_start_date is not None:
        leg_week = iso_week(leg_start_date)
        leg_keys = [wk for wk in all_prior_keys if wk >= leg_week]
        if len(leg_keys) > len(selected_keys):
            selected_keys = leg_keys

    prices = cycle_info.get("prices") or []
    prior_weeks: list[dict[str, Any]] = []
    prior_notes: list[str] = []
    seen_non_p1 = False

    for wk in selected_keys:
        chosen = _select_week_nhnl_source(wk, daily, reports_by_week)
        if chosen is None:
            continue
        w_date: date = chosen["data_date"]
        w_p5_date: date | None = None
        if chosen["kind"] == "report":
            rep = chosen["report"]
            w_state = rep["reviewed_state"]
            if daily is not None and not daily.loc[: w_date.isoformat()].empty:
                _, w_p5_date = _classify_csv_upto(daily, w_date)
            if w_p5_date is None:
                w_p5_date = rep["p5_trigger_date"]
        else:
            assert daily is not None
            w_cls, w_p5_date = _classify_csv_upto(daily, w_date)
            w_state = w_cls["state"]
            sup = chosen.get("superseded_report")
            if sup is not None:
                prior_notes.append(
                    f"历史周 {w_date.isoformat()} 报告 {sup['path'].name}"
                    f"（数据截至 {sup['data_date'].isoformat()}，复核状态 {sup['reviewed_state']}）"
                    f"早于同周 CSV（{w_date.isoformat()}，脚本状态 {w_state}），已按较新 CSV 计算。"
                )

        w_complete = not detect_week_in_progress(
            w_date,
            analysis_date,
            prices=prices,
            is_us_market=is_us_market,
        )

        w_cycle_state: str | None = None
        w_leg_start: str | None = None
        w_anchor: date | None = None
        if prices:
            sub_prices = [p for p in prices if p.date <= w_date]
            if len(sub_prices) >= 2:
                sub_res = cc.detect(sub_prices, guard_days=cc.DEFAULT_GUARD_DAYS)
                if sub_res.current is not None:
                    w_cur = sub_res.current.to_dict()
                    w_cycle_state = cycle_state_from_current(w_cur)
                    w_leg_start = str(w_cur.get("start_date") or "")
                    w_anchor = cycle_anchor_date(w_cur)
        elif leg_start_date is None or w_date >= leg_start_date:
            w_cycle_state = cycle_info["cycle_state"]
            w_leg_start = leg_start_str or None
            w_anchor = cycle_info["anchor_date"]

        w_reappeared: bool | None = None
        if (
            w_cycle_state == "pending"
            and cycle_info["cycle_state"] == "pending"
            and w_leg_start == leg_start_str
        ):
            seen_non_p1, w_reappeared = update_pending_p1_tracker(seen_non_p1, w_state)

        prior_weeks.append({
            "week_end": w_date.isoformat(),
            "week_complete": w_complete,
            "cycle_state": w_cycle_state,
            "cycle_leg_start": w_leg_start,
            "anchor_date": w_anchor,
            "nhnl_state": w_state,
            "p5_trigger_date": w_p5_date,
            "p1_reappeared": w_reappeared,
        })

    p1_reappeared: bool | None = None
    if cycle_info["cycle_state"] == "pending":
        if seen_non_p1:
            p1_reappeared = True
        elif daily is not None and not daily.empty and (
            leg_start_date is None or daily.index[0].date() <= leg_start_date
        ):
            p1_reappeared = False
        else:
            p1_reappeared = None

    return prior_weeks, p1_reappeared, prior_notes


def _empty_nhnl_info(skip_reason: str, ignored_notes: list[str] | None = None) -> dict[str, Any]:
    return {
        "available": False,
        "freshness": "无数据",
        "conflict_evaluated": False,
        "skip_reason": skip_reason,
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
        "notes": ignored_notes or [],
    }


def _load_nhnl(
    code: str,
    cache_root: Path,
    monitor_dir: Path,
    cycle_date: date,
    cycle_info: dict[str, Any],
    *,
    is_us_market: bool,
    nhnl_csv_path: Path | None,
    nhnl_report_path: Path | None,
    prev_nhnl_report_path: Path | None,
    analysis_date: date,
    as_of: date | None,
    week_in_progress_override: bool | None,
    nhnl_as_of: date | None = None,
) -> dict[str, Any]:
    # Allow same-ISO-week breadth data up to Friday (respecting --as-of when given).
    # ``nhnl_as_of`` pins the breadth cutoff separately from the price cutoff so a
    # finished report can be replayed exactly after the caches have moved on.
    breadth_cap = nhnl_as_of if nhnl_as_of is not None else as_of
    nhnl_cutoff = breadth_week_cutoff(cycle_date, breadth_cap)
    csv_path = nhnl_csv_path or (cache_root / "nhnl" / f"nhnl_daily_{code}.csv")
    daily: pd.DataFrame | None = None
    if csv_path.exists():
        raw_df = pd.read_csv(csv_path, index_col=0, parse_dates=True).sort_index()
        raw_df = raw_df.loc[: nhnl_cutoff.isoformat()]
        if "weekly_ratio" in raw_df.columns:
            raw_df = raw_df.dropna(subset=["weekly_ratio"])
        daily = raw_df if not raw_df.empty else None

    reports_by_week, ignored_notes = _index_nhnl_reports_by_week(
        monitor_dir,
        code,
        nhnl_cutoff,
        explicit_report=nhnl_report_path,
        explicit_prev_report=prev_nhnl_report_path,
    )

    if daily is None and not reports_by_week:
        return _empty_nhnl_info("缺少宽度数据（未找到 nhnl_daily CSV 与可用 nhnl 报告）", ignored_notes)

    cycle_wk = iso_week(cycle_date)
    current_choice = _select_week_nhnl_source(cycle_wk, daily, reports_by_week)
    same_week = current_choice is not None

    if current_choice is None:
        # Pick the newest available stale source for display only; do not judge conflict.
        latest_wk_candidates: list[tuple[int, int]] = []
        if daily is not None and not daily.empty:
            latest_wk_candidates.append(iso_week(daily.index[-1].date()))
        if reports_by_week:
            latest_wk_candidates.append(max(reports_by_week))
        current_choice = _select_week_nhnl_source(max(latest_wk_candidates), daily, reports_by_week)
        assert current_choice is not None

    nhnl_date: date = current_choice["data_date"]
    week_in_progress = detect_week_in_progress(
        nhnl_date,
        analysis_date,
        cycle_date=cycle_date,
        prices=cycle_info.get("prices"),
        is_us_market=is_us_market,
        override=week_in_progress_override,
    )

    csv_class: dict[str, Any] | None = None
    csv_p5_date: date | None = None
    if daily is not None and not daily.loc[: nhnl_date.isoformat()].empty:
        csv_class, csv_p5_date = _classify_csv_upto(daily, nhnl_date)

    if current_choice["kind"] == "report":
        rep = current_choice["report"]
        source = str(rep["path"])
        reviewed_state = rep["reviewed_state"]
        script_state = rep["script_state"]
        triggers = rep["triggers"]
        n_universe = rep["universe"]
        p5_trigger_date = csv_p5_date or rep["p5_trigger_date"]
    else:
        assert csv_class is not None and daily is not None
        source = str(csv_path)
        reviewed_state = csv_class["state"]
        script_state = csv_class["state"]
        triggers = []
        n_universe = int(daily["n_eligible"].max()) if "n_eligible" in daily.columns else None
        p5_trigger_date = csv_p5_date
        if current_choice.get("superseded_report") is not None:
            sup = current_choice["superseded_report"]
            ignored_notes.append(
                f"同周报告 {sup['path'].name}（数据截至 {sup['data_date'].isoformat()}）"
                f"早于 CSV（{nhnl_date.isoformat()}），已改用更新的 CSV。"
            )

    latest_ratio = latest_nh = latest_nl = None
    if daily is not None and not daily.loc[: nhnl_date.isoformat()].empty:
        weekly_df = rnh.weekly_frame(daily.loc[: nhnl_date.isoformat()])
        if not weekly_df.empty:
            row = weekly_df.iloc[-1]
            latest_ratio = float(row["ratio"])
            latest_nh = int(row["nh"])
            latest_nl = int(row["nl"])

    prior_weeks: list[dict[str, Any]] = []
    p1_reappeared: bool | None = None
    if same_week:
        prior_weeks, p1_reappeared, prior_notes = _reconstruct_prior_weeks(
            iso_week(nhnl_date),
            daily,
            reports_by_week,
            cycle_info,
            is_us_market=is_us_market,
            analysis_date=analysis_date,
        )
        ignored_notes.extend(prior_notes)

    return {
        "available": True,
        "freshness": "最新" if same_week else "过期",
        "conflict_evaluated": same_week,
        "skip_reason": (
            None
            if same_week
            else (
                f"宽度数据截至 {nhnl_date.isoformat()}（ISO 周 {iso_week(nhnl_date)}）"
                f"与周期数据 {cycle_date.isoformat()}（ISO 周 {cycle_wk}）不在同一周，"
                "不判冲突，请重跑 monitor-nhnl-bottom"
            )
        ),
        "source": source,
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
        "notes": ignored_notes,
    }


def _close_on_or_before(prices: list[cc.PricePoint], target: date) -> float | None:
    if not prices:
        return None
    dates = [p.date for p in prices]
    idx = bisect.bisect_right(dates, target) - 1
    return None if idx < 0 else prices[idx].close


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
    empty = {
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
    if not path.exists():
        return empty

    series = iv.load_series(path, as_of=cycle_date)
    latest = series.latest(cycle_date)
    if latest is None:
        return empty

    obs_date, obs_pe = latest
    ranked = iv.windowed_percentile(obs_pe, series, obs_date, years, include_end=True)
    w_label = iv.window_label(years, ranked)
    qs = iv.windowed_quantiles(series, obs_date, years, (25.0, 50.0, 75.0), include_end=True)
    meta = iv.meta_for_series_file(path)
    stale_days = (cycle_date - obs_date).days
    freshness = "最新" if stale_days <= VALUATION_MAX_STALE_DAYS else "过期"
    freshness_note = "" if freshness == "最新" else f"估值观测距 cycle 截止日已 {stale_days} 天（> {VALUATION_MAX_STALE_DAYS} 天），仍展示"

    obs_close = _close_on_or_before(prices, obs_date)
    quantiles: dict[str, float] | None = None
    ladder_levels: list[dict[str, Any]] = []
    if qs is not None:
        quantiles = {"p25": qs[25.0], "p50": qs[50.0], "p75": qs[75.0]}
        if obs_close is not None and obs_pe > 0:
            for label, q_pe in (("25% 分位", qs[25.0]), ("50% 分位", qs[50.0]), ("75% 分位", qs[75.0])):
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
        "meta_description": iv.describe_source(meta, "pe"),
        "data_date": obs_date,
        "latest_pe": obs_pe,
        "percentile": ranked.percentile if ranked else None,
        "observations": ranked.observations if ranked else 0,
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
        void_level = float(current["void_line"]) if current.get("void_line") is not None else None
        if void_level is not None:
            rows.append({
                "label": "作废线",
                "level": void_level,
                "kind": "cycle",
                "meaning": "收盘跌破即反弹作废，前一轮熊市延续",
                "is_latest": False,
            })
        reverse_level = float(current["reverse_line"])
        reverse_meaning = "较本轮最高收盘跌满 20% 确认新熊市"
        if void_level is not None and reverse_level < void_level:
            reverse_meaning += "（低于作废线，作废先触发）"
        rows.append({
            "label": "熊市确认线",
            "level": reverse_level,
            "kind": "cycle",
            "meaning": reverse_meaning,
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
    nhnl_as_of: date | None = None,
) -> dict[str, Any]:
    """Build a complete structured regime snapshot for one registered index."""
    registry = load_registry(registry_path)
    entry = resolve_index(raw_code, registry)
    code = entry["code"]
    is_us_market = is_us_market_index(entry)
    today = analysis_date or as_of or date.today()
    if latest_trading_day is not None:
        expected_latest = latest_trading_day
    elif as_of is not None:
        expected_latest = most_recent_trading_day(as_of, is_us_market)
    else:
        expected_latest = previous_trading_day(today, is_us_market)

    cycle_info = _load_cycle(code, cache_root, cycles_json, close_file, as_of, expected_latest)
    cycle_date = cycle_info["data_date"]

    bull_info: dict[str, Any] | None = None
    pending_odds_note: str | None = None
    if cycle_info["cycle_state"] == "pending":
        bull_info, pending_odds_note = _find_cycle_bull_report(
            monitor_dir, code, cycle_date, cycle_info["leg_start"], cycle_bull_report
        )

    nhnl_info = _load_nhnl(
        code,
        cache_root,
        monitor_dir,
        cycle_date,
        cycle_info,
        is_us_market=is_us_market,
        nhnl_csv_path=nhnl_csv,
        nhnl_report_path=nhnl_report,
        prev_nhnl_report_path=prev_nhnl_report,
        analysis_date=today,
        as_of=as_of,
        week_in_progress_override=week_in_progress,
        nhnl_as_of=nhnl_as_of,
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
        current_week_date=nhnl_info["data_date"],
        conflict_evaluated=nhnl_info["conflict_evaluated"],
        skip_reason=nhnl_info["skip_reason"],
    )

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
            current_week_date=nhnl_info["data_date"],
            conflict_evaluated=True,
        )
        script_same_conclusion = (
            script_regime["prompt_code"] == regime["prompt_code"]
            and script_regime["prompt"] == regime["prompt"]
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
        "title": f"{entry['name']}（{code}）周期判断：{regime['cycle_label']}（{today.isoformat()}）",
        "cycle": {
            "state": cycle_info["cycle_state"],
            "label": cycle_info["cycle_label"],
            "data_date": cycle_date.isoformat(),
            "expected_latest": expected_latest.isoformat(),
            "source": cycle_info["source"],
            "close_source": cycle_info["close_source"],
            "freshness": cycle_info["freshness"],
            "freshness_note": cycle_info["freshness_note"],
            "current": cycle_info["current"],
            "bull_report": str(bull_info["path"]) if bull_info else None,
            "pending_odds": bull_info["odds_text"] if bull_info else None,
            "pending_odds_source": str(bull_info["path"]) if bull_info else None,
            "pending_odds_date": bull_info["data_date"].isoformat() if (bull_info and bull_info["data_date"]) else None,
            "pending_odds_note": pending_odds_note,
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
            "notes": nhnl_info["notes"],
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
            "quantiles": val_info["quantiles"],
            "cyclical_earnings": val_info["cyclical_earnings"],
            "cyclical_note": val_info["cyclical_note"],
            "display_only_note": VALUATION_DISPLAY_ONLY_NOTE,
        },
        "regime": regime,
        "ladder": ladder,
        "settle_date": settle_date,
    }


# --------------------------------------------------------------------------
# Modular Markdown renderer
# --------------------------------------------------------------------------


def short_cycle_cell(snap: dict[str, Any]) -> str:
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
    if regime["relation"] == "一致":
        return "与周期一致，不构成冲突"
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


def _prompt_headline(reg: dict[str, Any]) -> str:
    if not reg["conflict_evaluated"]:
        return "未判冲突"
    if reg["prompt"]:
        return reg["prompt"]
    if reg["relation"] == "一致":
        return "与周期一致（无冲突）"
    return "无信号"


def _render_scope(snap: dict[str, Any]) -> list[str]:
    idx = snap["index"]
    lines = [
        f"# {snap['title']}",
        "",
        f"> **分析日期：{snap['analysis_date']}；行情数据截至：{snap['cycle']['data_date']}。**",
        "",
        f"<!-- regime-inputs: {json.dumps(report_inputs(snap), ensure_ascii=False)} -->",
        f"<!-- regime-draft-conclusion: {conclusion_fingerprint(default_conclusion_lines(snap))} -->",
        "",
        "## 适用范围",
        "",
        f"- 标的：{idx['name']}（标准代码 `{idx['code']}`），类型：{idx['type']}，名义成分数：{idx['nominal_constituents']} 只。",
    ]
    if idx["scope_warnings"]:
        lines.extend(f"- **范围提示：{w}**" for w in idx["scope_warnings"])
    else:
        lines.append("- 宽基指数，完整适用。")
    return lines


def report_inputs(snap: dict[str, Any]) -> dict[str, Any]:
    """Effective cutoffs behind a snapshot, embedded in the Markdown so the HTML can replay it exactly."""
    nhnl = snap["nhnl"]
    return {
        "analysis_date": snap["analysis_date"],
        "as_of": snap["cycle"]["data_date"],
        "latest_trading_day": snap["cycle"].get("expected_latest"),
        "nhnl_as_of": nhnl["data_date"] if nhnl["available"] else None,
        "week_in_progress": nhnl["week_in_progress"] if nhnl["available"] else None,
    }


def read_report_inputs(text: str) -> dict[str, Any] | None:
    """Parse the ``regime-inputs`` marker written by :func:`report_inputs`; None when absent or invalid."""
    match = REPORT_INPUTS_RE.search(text)
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _extract_odds_lead(pending_odds: str | None) -> str | None:
    """Pull the first bold probability sentence from cycle's pending-odds block, if present."""
    if not pending_odds:
        return None
    for line in pending_odds.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("- "):
            continue
        cleaned = stripped.replace("**", "")
        if "概率" in cleaned or "%" in cleaned or "％" in cleaned:
            first_sent = cleaned.split("。")[0].strip()
            if first_sent:
                return first_sent + "。"
    return None


def default_conclusion_lines(snap: dict[str, Any]) -> list[str]:
    """Deterministic fallback for ``## 核心结论`` (intended to be refined by the agent in Step 3)."""
    idx, cyc, nhnl, val, reg = snap["index"], snap["cycle"], snap["nhnl"], snap["valuation"], snap["regime"]
    cur = cyc["current"]
    state = cyc["state"]
    code = idx["code"]
    latest_close = float(cur["latest_close"])
    data_date = cyc["data_date"]

    if state == "pending":
        days = (cc.parse_date(data_date) - cc.parse_date(str(cur["start_date"]))).days
        odds_lead = _extract_odds_lead(cyc.get("pending_odds"))
        odds_tail = f"按周期历史统计，{odds_lead}" if odds_lead else "能否升级为新牛市仍待价格与时间确认。"
        lead = (
            f"**对 {code}（截至 {data_date}）而言，目前处于「反弹（牛市待确认）」第 {days} 天**——"
            f"已走出纯熊市寻底、进入见底后的反弹检验期。{odds_tail}"
        )
        void_line = float(cur["void_line"])
        settle_line = float(cur["settle_line"])
        void_pct = _format_pct((void_line / latest_close - 1.0) * 100.0)
        settle_pct = _format_pct((settle_line / latest_close - 1.0) * 100.0)
        bullets = [
            f"**坐实条件**：收盘突破转牛线 **{settle_line:,.2f}**（{settle_pct}），或过转牛观察日 `{cur['settle_date']}` 后再创新高。",
            f"**证伪条件**：收盘跌破作废线 **{void_line:,.2f}**（{void_pct}）即判反弹作废、熊市延续。",
        ]
    elif state == "bull":
        rev_line = float(cur["reverse_line"])
        rev_pct = _format_pct((rev_line / latest_close - 1.0) * 100.0)
        lead = (
            f"**对 {code}（截至 {data_date}）而言，当前处于已确认的「牛市」周期**——"
            f"按周期{DEFAULT_ACTIONS['bull']}，守住熊市确认线 {rev_line:,.2f}（{rev_pct}）前维持牛市定性。"
        )
        bullets = [
            f"**转熊裁决线**：收盘跌破熊市确认线 **{rev_line:,.2f}**（{rev_pct}）才确认转熊。",
        ]
    else:
        rev_line = float(cur["reverse_line"])
        rev_pct = _format_pct((rev_line / latest_close - 1.0) * 100.0)
        lead = (
            f"**对 {code}（截至 {data_date}）而言，当前仍处于「熊市」周期**——"
            f"按周期{DEFAULT_ACTIONS['bear']}，在突破牛市确认线 {rev_line:,.2f}（{rev_pct}）前不提前宣称见底反转。"
        )
        bullets = [
            f"**转强观察线**：收盘涨破牛市确认线 **{rev_line:,.2f}**（{rev_pct}）才进入反弹待确认阶段。",
        ]

    if reg["conflict_evaluated"] and reg["prompt"]:
        bullets.append(
            f"**宽度辅助参考**：当前为 {SHORT_STATE_NAMES.get(nhnl['reviewed_state'], nhnl['reviewed_state'])}，"
            f"提示「{reg['prompt']}」（参考动作：{reg['action']}）。"
        )
    elif state == "bull" and reg.get("safety_note"):
        bullets.append(f"**风控提醒**：{reg['safety_note']}。")

    if val["available"] and val.get("percentile") is not None:
        bullets.append(
            f"**估值水位（仅展示）**：TTM P/E {val['latest_pe']:.1f}x，处于 {val['window_label']} {val['percentile']:.1f}% 分位"
            + ("（盈利周期股需防盈利拐头导致分位失真）。" if val.get("cyclical_earnings") else "。")
        )

    return [lead, "", *(f"- {b}" for b in bullets)]


def conclusion_fingerprint(lines: list[str]) -> str:
    """Whitespace-insensitive hash of a ``## 核心结论`` body."""
    body = "\n".join(" ".join(ln.split()) for ln in lines if ln.strip())
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def is_authored_conclusion(lines: list[str], snap: dict[str, Any], report_text: str = "") -> bool:
    """True when the conclusion is no longer the script's own draft.

    The draft hash embedded by ``--write`` is authoritative because sub-reports quoted by the
    draft may change later; reports without the marker compare with a regenerated draft.
    """
    if not any(ln.strip() for ln in lines):
        return False
    match = DRAFT_CONCLUSION_RE.search(report_text)
    draft = match.group(1) if match else conclusion_fingerprint(default_conclusion_lines(snap))
    return conclusion_fingerprint(lines) != draft


def snapshot_payload(
    snap: dict[str, Any],
    conclusion: list[str] | None = None,
    *,
    authored: bool = False,
) -> dict[str, Any]:
    """Public JSON form of a snapshot: the readings plus the conclusion readers see and who wrote it."""
    lines = conclusion if conclusion else default_conclusion_lines(snap)
    return {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        **snap,
        "conclusion": {
            "authored": bool(conclusion) and authored,
            "lines": [ln for ln in lines if ln.strip()],
        },
    }


def _render_conclusion(snap: dict[str, Any]) -> list[str]:
    return ["", "## 核心结论", "", *default_conclusion_lines(snap)]


PLAIN_NHNL_MEANING = {
    "P0": "成分股连续多周无人创新高且新低冒头，内部走弱",
    "P1": "大批成分股跌破 52 周新低，出现恐慌抛压",
    "P2": "恐慌抛压暂缓，但尚未走出确认反转结构",
    "P3": "指数探底但创新低个股明显减少，出现底背离苗头",
    "P4": "底背离后短期宽度回暖，出现试探性转强信号",
    "P5": "大面积成分股创出 52 周新高，上涨获内部宽度共振",
    "P6": "多数成分股仍在回调休整，尚未形成大面积创新高",
    "PX": "新高与新低双双枯竭，处于方向选择前的观望期",
    "NEUTRAL": "成分股新高新低整体均衡，无明显偏强或偏弱信号",
}


def _valuation_band_word(pct: float) -> str:
    if pct > 90.0:
        return "极端偏高"
    if pct >= 70.0:
        return "偏高"
    if pct >= 30.0:
        return "中性"
    return "偏低"


def plain_summary_items(snap: dict[str, Any]) -> list[str]:
    """The 4 one-minute plain-language takeaways (no internal skill names or raw jargon)."""
    cyc, nhnl, val, reg = snap["cycle"], snap["nhnl"], snap["valuation"], snap["regime"]
    cur = cyc["current"]
    latest_close = float(cur["latest_close"])
    state = cyc["state"]

    # 1. Cycle in plain language
    if state == "pending":
        days = (cc.parse_date(cyc["data_date"]) - cc.parse_date(str(cur["start_date"]))).days
        cyc_line = (
            f"**周期：{reg['cycle_label']}（第 {days} 天）。** "
            f"最新收盘 {latest_close:,.2f}（{cyc['data_date']}），已从低点涨超 20%，"
            "但未突破前高或满半年，暂不按正式牛市算。"
        )
    elif state == "bull":
        rev_line = float(cur["reverse_line"])
        rev_pct = _format_pct((rev_line / latest_close - 1.0) * 100.0)
        cyc_line = (
            f"**周期：{reg['cycle_label']}。** "
            f"最新收盘 {latest_close:,.2f}（{cyc['data_date']}），"
            f"守住熊市确认线 {rev_line:,.2f}（{rev_pct}）前维持牛市定性。"
        )
    else:
        rev_line = float(cur["reverse_line"])
        rev_pct = _format_pct((rev_line / latest_close - 1.0) * 100.0)
        cyc_line = (
            f"**周期：{reg['cycle_label']}。** "
            f"最新收盘 {latest_close:,.2f}（{cyc['data_date']}），"
            f"站上牛市确认线 {rev_line:,.2f}（{rev_pct}）前仍按熊市防守。"
        )

    # 2. Breadth in plain language
    p_head = _prompt_headline(reg)
    if not nhnl["available"]:
        b_summary = "暂无成分股宽度数据，本次不判冲突。"
    elif not nhnl["conflict_evaluated"]:
        b_summary = "宽度数据与行情不在同一周，已跳过冲突判定。"
    else:
        rev = str(nhnl["reviewed_state"])
        plain_meaning = PLAIN_NHNL_MEANING.get(rev, SHORT_STATE_NAMES.get(rev, rev))
        if nhnl["override_mismatch"]:
            same_text = "（人工复核与脚本结论一致）" if nhnl["script_same_conclusion"] else "（以人工复核为准）"
            b_summary = f"{plain_meaning}{same_text}。"
        else:
            b_summary = f"{plain_meaning}。"
    breadth_line = f"**宽度：{p_head}。** {b_summary}"

    # 3. Action & concrete decision levels
    if state == "pending":
        v = float(cur["void_line"])
        s = float(cur["settle_line"])
        level_detail = (
            f"跌破 {v:,.2f}（{_format_pct((v / latest_close - 1.0) * 100.0)}）反弹作废，"
            f"突破 {s:,.2f}（{_format_pct((s / latest_close - 1.0) * 100.0)}）确认转牛。"
        )
    elif state == "bull":
        r = float(cur["reverse_line"])
        level_detail = f"收盘跌破 {r:,.2f}（{_format_pct((r / latest_close - 1.0) * 100.0)}）确认转熊。"
    else:
        r = float(cur["reverse_line"])
        level_detail = f"收盘突破 {r:,.2f}（{_format_pct((r / latest_close - 1.0) * 100.0)}）进入反弹观察。"
    if reg.get("safety_note"):
        level_detail += "没有预警不等于安全。"
    if reg.get("week_in_progress_note"):
        level_detail += "本周尚未收盘，暂不计入两周确认。"
    action_line = f"**动作：{reg['action']}。** {level_detail}"

    # 4. Valuation in plain language
    if val["available"]:
        if val["percentile"] is not None:
            band = _valuation_band_word(float(val["percentile"]))
            val_head = f"**估值：P/E {val['latest_pe']:.1f} 倍，处于{val['window_label']} {val['percentile']:.1f}% 分位（{band}）。**"
        else:
            val_head = f"**估值：P/E {val['latest_pe']:.1f} 倍（样本不足，暂不给分位）。**"
        cyc_hint = "周期行业需防盈利下滑把 P/E 被动推高。" if val.get("cyclical_earnings") else ""
        val_line = f"{val_head} 仅作贵贱参考，不改变上方操作。{cyc_hint}"
    else:
        val_line = "**估值：暂无数据。** 估值仅作参考，不影响上方结论或操作。"

    return [cyc_line, breadth_line, action_line, val_line]


def _render_plain_summary(snap: dict[str, Any]) -> list[str]:
    items = plain_summary_items(snap)
    return ["", "## 一分钟白话速读", "", *(f"{i}. {item}" for i, item in enumerate(items, 1))]


def _render_stage_card(snap: dict[str, Any]) -> list[str]:
    cyc, reg = snap["cycle"], snap["regime"]
    if cyc["state"] == "pending":
        if cyc["pending_odds"]:
            odds_cell = f"见下方引用（`{Path(cyc['pending_odds_source']).name}`，数据截至 {cyc['pending_odds_date']}；宽度不修正）"
        else:
            odds_cell = f"待补充（{cyc['pending_odds_note'] or '未找到本轮对应的 cycle 牛市报告结局概率段落'}）"
    else:
        odds_cell = "—（仅待确认阶段显示）"

    if not reg["conflict_evaluated"]:
        prompt_cell = "未判冲突"
    elif reg["prompt"]:
        prompt_cell = reg["prompt"] + ("（**未验证**）" if reg["unverified"] else "")
    elif reg["relation"] == "一致":
        prompt_cell = "无（与周期一致）"
    else:
        prompt_cell = "无"

    lines = [
        "",
        "## 阶段卡",
        "",
        "| 字段 | 结论 |",
        "|---|---|",
        f"| cycle 状态（定牛熊） | {reg['cycle_label']} |",
        f"| 拐点提示 | {prompt_cell} |",
        f"| 动作 | {reg['action']} |",
        f"| 裁决线 | {reg['decision_line']} |",
        f"| 反弹结局概率（仅待确认） | {odds_cell} |",
    ]
    if reg.get("safety_note"):
        lines += ["", f"> {reg['safety_note']}"]
    if reg.get("week_in_progress_note"):
        lines += ["", f"> 进行中周提示：{reg['week_in_progress_note']}"]
    if cyc["state"] == "pending" and cyc["pending_odds"]:
        lines += [
            "",
            f"**cycle 报告原始结局概率与估值格（来源：`{cyc['pending_odds_source']}`，数据截至 {cyc['pending_odds_date']}，未受宽度修正）：**",
            "",
        ]
        lines.extend(f"> {ln}" for ln in cyc["pending_odds"].splitlines())
    return lines


def _render_reading_card(snap: dict[str, Any]) -> list[str]:
    cyc, nhnl, val = snap["cycle"], snap["nhnl"], snap["valuation"]
    cyc_fresh = cyc["freshness"] + (f"（{cyc['freshness_note']}）" if cyc["freshness_note"] else "")
    if not nhnl["available"]:
        nhnl_val, nhnl_date, nhnl_fresh = "无数据", "—", "无数据（不判冲突）"
    else:
        ratio_str = f"，周比率 {nhnl['latest_ratio']:+.3f}".replace("-", "−") if nhnl["latest_ratio"] is not None else ""
        nhnl_val = (
            f"脚本：{nhnl['script_state']}（{SHORT_STATE_NAMES[nhnl['script_state']]}）；"
            f"复核：{nhnl['reviewed_state']}（{SHORT_STATE_NAMES[nhnl['reviewed_state']]}）{ratio_str}"
        )
        nhnl_date = nhnl["data_date"] or "—"
        nhnl_fresh = nhnl["freshness"]
        if not nhnl["conflict_evaluated"]:
            nhnl_fresh += "（不判冲突，提示重跑）"
        elif nhnl["week_in_progress"]:
            nhnl_fresh += "（本周未走完）"

    if val["available"]:
        pct_text = f"{val['percentile']:.1f}%" if val["percentile"] is not None else "样本不足"
        val_cell = f"TTM P/E {val['latest_pe']:.1f}x（{val['window_label']}分位 {pct_text}）"
        val_date = val["data_date"] or "—"
        val_fresh = val["freshness"] + (f"（{val['freshness_note']}）" if val["freshness_note"] else "")
    else:
        val_cell, val_date, val_fresh = "无数据", "—", "无数据"

    lines = [
        "",
        "## 三维读数卡",
        "",
        "| 维度 | 结论 / 读数 | 来源文件 | 数据日期 | 新鲜度 |",
        "|---|---|---|---|---|",
        f"| 周期（`monitor-index-cycle`） | {short_cycle_cell(snap)} | `{cyc['source']}` | {cyc['data_date']} | {cyc_fresh} |",
        f"| 宽度（`monitor-nhnl-bottom`） | {nhnl_val} | `{nhnl['source']}` | {nhnl_date} | {nhnl_fresh} |",
        f"| 估值（`monitor-index-valuation` 共用缓存） | {val_cell} | `{val['source']}` | {val_date} | {val_fresh} |",
        "",
        f"- {VALUATION_DISPLAY_ONLY_NOTE}",
    ]
    if val["cyclical_note"]:
        lines.append(f"- {val['cyclical_note']}")
    for note in nhnl.get("notes", []):
        lines.append(f"- {note}")
    return lines


def conflict_items(snap: dict[str, Any]) -> list[str]:
    """Conflict-interpretation bullets (Markdown bodies); empty when there is nothing to explain."""
    nhnl, reg = snap["nhnl"], snap["regime"]
    if not (
        reg["prompt"]
        or reg["filter_note"]
        or nhnl["override_mismatch"]
        or not reg["conflict_evaluated"]
        or reg["week_in_progress"]
    ):
        return []
    lines: list[str] = []
    if not reg["conflict_evaluated"]:
        lines.append(f"未判冲突：{nhnl['skip_reason']}。")
        return lines
    lines.append(f"规则格：`{reg['cycle_label']}` × `{nhnl['reviewed_state']}` → 关系「{reg['relation']}」。")
    if nhnl["override_mismatch"]:
        comp = (
            "两种状态结论相同。"
            if nhnl["script_same_conclusion"]
            else f"脚本状态对应提示为「{nhnl['script_prompt'] or '无信号'}」，以人工复核结果为准。"
        )
        lines.append(
            f"状态差异：脚本机械判定 `{nhnl['script_state']}`，人工复核为 `{nhnl['reviewed_state']}`；"
            f"已按人工复核状态判断。{comp}"
        )
    if reg["filter_note"]:
        lines.append(f"过滤说明：{reg['filter_note']}")
    if reg["prompt"]:
        streak_note = f"（已完成连续 {reg['streak_weeks']} 个完整周确认）" if reg["requires_two_weeks"] else "（当周生效）"
        lines.append(f"提示与动作：**{reg['prompt']}**{streak_note} → **{reg['action']}**；裁决线：**{reg['decision_line']}**。")
    if reg["unverified_note"]:
        lines.append(f"样本提醒：{reg['unverified_note']}")
    if reg["week_in_progress_note"]:
        lines.append(f"进行中周：{reg['week_in_progress_note']}")
    return lines


def _render_conflict_section(snap: dict[str, Any]) -> list[str]:
    items = conflict_items(snap)
    if not items:
        return []
    return ["", "## 冲突解读", "", *(f"- {item}" for item in items)]


def _render_price_ladder(snap: dict[str, Any]) -> list[str]:
    lines = [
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
    lines.append("- 估值分位点位公式：`P/E 观测日收盘 × 目标分位 P/E ÷ 观测 P/E`（与 `index_valuation.windowed_quantiles` 共用严格低于占比口径，假设盈利不变）。")
    lines.append("- NH-NL 非点位触发条件：")
    triggers = snap["nhnl"]["non_price_triggers"]
    if triggers:
        lines.extend(f"  - {item}" for item in triggers)
    else:
        lines.append("  - 暂无宽度触发器数据。")
    return lines


def next_review_items(snap: dict[str, Any]) -> list[str]:
    """Next-review checklist bullets (Markdown bodies)."""
    cyc, nhnl, reg = snap["cycle"], snap["nhnl"], snap["regime"]
    cur = cyc["current"]
    lines: list[str] = []
    if cyc["state"] == "pending":
        lines.append(
            f"价格收盘跌破作废线 {float(cur['void_line']):,.2f}、突破转牛线 {float(cur['settle_line']):,.2f}，"
            f"或到达转牛观察日 `{cur['settle_date']}` 后再创新高。"
        )
    else:
        label = "熊市确认线" if cyc["state"] == "bull" else "牛市确认线"
        lines.append(f"价格收盘触及{label} {float(cur['reverse_line']):,.2f}。")
    if reg["status"] == "watch":
        lines.append("本周收盘后重跑宽度，核对是否完成连续 2 个完整周确认。")
    if cyc["freshness"] != "最新":
        lines.append("`monitor-index-cycle` 数据过期，重跑更新后重新汇总。")
    if nhnl["freshness"] != "最新":
        lines.append("`monitor-nhnl-bottom` 数据过期或缺失，补齐同周宽度报告后重新汇总。")
    lines.append("每月或估值显著变动时刷新 `output/cache/market-data/index-valuation/`。")
    return lines


def _render_next_review(snap: dict[str, Any]) -> list[str]:
    return ["", "## 下次复查条件", "", *(f"- {item}" for item in next_review_items(snap))]


def _render_comparisons(snap: dict[str, Any], comparisons: list[dict[str, Any]] | None) -> list[str]:
    if not comparisons:
        return []
    lines = [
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
            f"| {name} | {short_cycle_cell(item)} | {_short_breadth_cell(item['nhnl'])} "
            f"| {_short_prompt_cell(item)} | {_short_action_cell(item)} |"
        )
    return lines


def render_markdown(snap: dict[str, Any], comparisons: list[dict[str, Any]] | None = None) -> str:
    lines: list[str] = []
    lines.extend(_render_scope(snap))
    lines.extend(_render_conclusion(snap))
    lines.extend(_render_plain_summary(snap))
    lines.extend(_render_stage_card(snap))
    lines.extend(_render_reading_card(snap))
    lines.extend(_render_conflict_section(snap))
    lines.extend(_render_price_ladder(snap))
    lines.extend(_render_next_review(snap))
    lines.extend(_render_comparisons(snap, comparisons))
    lines += [
        "",
        "## 免责声明",
        "",
        "本报告为公开数据的客观汇总与规则提示，不构成投资建议。不输出置信度打分；估值与宽度均不改写 `monitor-index-cycle` 的价格牛熊判定。",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def add_snapshot_arguments(parser: argparse.ArgumentParser) -> None:
    """Register the build_snapshot() inputs shared by build_regime.py and render_regime_html.py.

    ``--code`` and ``--monitor-dir`` are left to each caller (required vs. inferred).
    """
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY_PATH)
    parser.add_argument("--cache-root", type=Path, default=DEFAULT_CACHE_ROOT)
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


def week_override_from_args(args: argparse.Namespace) -> bool | None:
    return True if args.week_in_progress else (False if args.week_complete else None)


def snapshot_kwargs(args: argparse.Namespace, monitor_dir: Path) -> dict[str, Any]:
    """build_snapshot() keyword arguments from a parser populated by :func:`add_snapshot_arguments`."""
    return {
        "cache_root": args.cache_root,
        "monitor_dir": monitor_dir,
        "registry_path": args.registry,
        "analysis_date": args.analysis_date,
        "as_of": args.as_of,
        "latest_trading_day": args.latest_trading_day,
        "cycles_json": args.cycles_json,
        "close_file": args.close_file,
        "cycle_bull_report": args.cycle_bull_report,
        "nhnl_csv": args.nhnl_csv,
        "nhnl_report": args.nhnl_report,
        "prev_nhnl_report": args.prev_nhnl_report,
        "valuation_file": args.valuation_file,
        "week_in_progress": week_override_from_args(args),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--code", required=True, help="index code or registered alias (e.g. SOX, NDX, STAR50)")
    parser.add_argument("--compare", action="append", default=[], help="extra index code(s) for Section 7 table")
    parser.add_argument("--monitor-dir", type=Path, default=DEFAULT_MONITOR_DIR)
    add_snapshot_arguments(parser)
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--output", type=Path, help="explicit output file path (non-overwriting)")
    parser.add_argument("--write", action="store_true", help="write Markdown report to output/monitor/monitor-market-regime-{CODE}-{YYYY-MM-DD}.md")
    return parser


def run(argv: list[str] | None = None) -> tuple[str, Path | None]:
    args = build_parser().parse_args(argv)
    if args.write and args.format == "json" and not args.output:
        raise ValueError("--write 仅支持输出约定路径的 Markdown 报告；如需保存 JSON 请显式传 --output <path>。")
    week_override = week_override_from_args(args)

    snap = build_snapshot(args.code, **snapshot_kwargs(args, args.monitor_dir))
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
        payload = snapshot_payload(snap)
        if comparisons:
            payload["comparisons"] = comparisons
        rendered = json.dumps(payload, ensure_ascii=False, indent=2)
    else:
        rendered = render_markdown(snap, comparisons)

    out_path: Path | None = None
    if args.output or args.write:
        default_out = (
            args.monitor_dir
            / f"monitor-market-regime-{snap['index']['code']}-{snap['analysis_date']}.md"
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

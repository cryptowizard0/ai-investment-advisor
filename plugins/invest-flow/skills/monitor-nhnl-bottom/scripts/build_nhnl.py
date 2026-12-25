#!/usr/bin/env python3
"""Elder NH-NL breadth state machine (Sell & Sell Short ch.10, "Groping for a Bottom").

Computes 252-session new-high/new-low breadth over a stock universe, rescales
Elder's US-wide absolute thresholds into universe-size-independent ratios,
evaluates the S1-S4 major-bottom checklist plus the P0-P6 state machine, and
adds index-level reads (Impulse System, value zone, autoenvelope, false
downside breakouts). Prints a Chinese markdown summary or JSON for the agent
to fold into the final monitor report; it does not write report files itself.

Data: a registered index (--preset) reads the shared daily-bar pool and the
index close cache; --prices-file/--index-file run on explicit files; --online
and custom --tickers-file universes download the members from yfinance.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

SHARED_DIR = Path(__file__).resolve().parents[2] / "market-data-router" / "scripts"
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))

import cache_paths  # noqa: E402
import daily_bars  # noqa: E402
import index_closes  # noqa: E402

# Elder's absolute thresholds on the ~7,000-issue US universe, in ratio form.
# weekly_ratio = 5-day rolling sum of (daily NH-NL / eligible count), range [-5, +5].
RATIO_CAPITULATION = -0.571  # Elder -4000: capitulation spike (S1)
RATIO_FLOOR = -0.857         # Elder -6000: never breached before Oct 2008
RATIO_BULL_CONFIRM = 0.357   # Elder +2500: bear rallies do not reach this
DIVERGENCE_SHALLOWER = 0.40  # second trough >=40% shallower (2008-09 calibration)
DEEP_WEEK = -0.35            # ~Elder -2500: minimum depth for a divergence anchor

# Registered indices and their dated constituent lists; applying current members
# to history carries survivorship bias.
def load_presets() -> tuple[dict[str, dict], dict[str, str]]:
    """Presets by name, plus the reason for each one that cannot be read.

    A broken list must not stop custom universes or the other indices, so
    nothing is raised here; ``load_universe`` reports the reason when asked.
    """
    presets, errors = {}, {}
    try:
        registry = daily_bars.load_registry()
    except (OSError, ValueError, KeyError) as exc:
        return {}, {"registry": f"无法读取指数登记表：{exc}"}
    for entry in registry:
        name = entry["code"].lower()
        try:
            presets[name] = {"tickers": daily_bars.constituents(entry),
                             "index": entry["yahoo_symbol"], "label": entry["code"],
                             "entry": entry}
        except (OSError, ValueError, KeyError) as exc:
            errors[name] = f"无法读取 {entry['code']} 的成分清单：{exc}"
    return presets, errors


PRESETS, PRESET_ERRORS = load_presets()

STATE_LABELS = {
    "P0": "宽度转熊预警（新高枯竭且新低潮已启动）",
    "P1": "宽度投降（周比率触及投降线，S1 触发）",
    "P2": "宽度生还确认（投降尖峰后回正，尚无有效底背离）",
    "P3": "宽度底背离成立（价格新低而新低家数明显减少）",
    "P4": "宽度战术确认（底背离后日线双螺旋二次金叉）",
    "P5": "宽度牛市确认（宽度站上确认线）",
    "P6": "宽度回调休整（确认线回落但结构未坏）",
    "PX": "P6/P0 宽度判定期（新高枯竭但零新低，等两侧触发器裁决）",
    "NEUTRAL": "宽度中性（无近期极端事件）",
}


def abs_thresholds(n_universe: int) -> dict:
    """Ratio thresholds converted back to absolute weekly member-counts for display."""
    return {
        "capitulation": RATIO_CAPITULATION * n_universe,
        "floor": RATIO_FLOOR * n_universe,
        "bull_confirm": RATIO_BULL_CONFIRM * n_universe,
    }


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def macd_hist(close: pd.Series) -> pd.Series:
    macd = ema(close, 12) - ema(close, 26)
    return macd - ema(macd, 9)


def impulse(close: pd.Series) -> pd.Series:
    """Elder Impulse System per bar: EMA13 and MACD histogram both rising (green), both falling (red), else blue."""
    e13, hist = ema(close, 13), macd_hist(close)
    up = (e13.diff() > 0) & (hist.diff() > 0)
    down = (e13.diff() < 0) & (hist.diff() < 0)
    return pd.Series("blue", index=close.index).mask(up, "green").mask(down, "red")


def compute_breadth(px: pd.DataFrame, lookback: int = 252) -> pd.DataFrame:
    """Daily NH/NL counts, NH-NL, weekly 5-day sum, and normalized weekly ratio."""
    prev_max = px.rolling(lookback).max().shift(1)
    prev_min = px.rolling(lookback).min().shift(1)
    eligible = prev_max.notna() & px.notna()
    nh = ((px > prev_max) & eligible).sum(axis=1)
    nl = ((px < prev_min) & eligible).sum(axis=1)
    n_elig = eligible.sum(axis=1)
    daily = nh - nl
    denom = n_elig.astype(float).replace(0.0, float("nan"))
    return pd.DataFrame({
        "nh": nh,
        "nl": nl,
        "daily_nhnl": daily,
        "weekly_nhnl": daily.rolling(5).sum(),
        "weekly_ratio": (daily / denom).rolling(5).sum(),
        "n_eligible": n_elig,
    })


def below_level_episodes(series: pd.Series, level: float = 0.0) -> list[dict]:
    """Contiguous stretches with value < level; trough value/date per stretch."""
    out: list[dict] = []
    cur: dict | None = None
    for dt, value in series.dropna().items():
        if value < level:
            if cur is None:
                cur = {"start": dt, "trough": value, "trough_date": dt, "end": None}
            elif value < cur["trough"]:
                cur["trough"], cur["trough_date"] = value, dt
        elif cur is not None:
            cur["end"] = dt
            out.append(cur)
            cur = None
    if cur is not None:
        out.append(cur)
    return out


def divergence_check(weekly_ratio: pd.Series, weekly_price: pd.Series,
                     shallower: float = DIVERGENCE_SHALLOWER,
                     min_first_trough: float = DEEP_WEEK) -> dict | None:
    """Most recent valid bullish divergence: price lower low, NH-NL trough much
    shallower, and a zero recross between the two troughs (episode separation)."""
    episodes = below_level_episodes(weekly_ratio, 0.0)
    for episode in episodes:
        end = episode["end"] or weekly_price.index[-1]
        segment = weekly_price.loc[episode["start"]:end]
        episode["price_low"] = float(segment.min()) if len(segment) else float("nan")
    found = None
    for first, second in zip(episodes, episodes[1:]):
        deep_enough = first["trough"] <= min_first_trough
        price_lower = second["price_low"] < first["price_low"]
        much_shallower = abs(second["trough"]) <= (1 - shallower) * abs(first["trough"])
        if deep_enough and price_lower and much_shallower:
            found = {"first": first, "second": second}
    return found


def double_helix_crossings(daily_nhnl: pd.Series, daily_nl: pd.Series,
                           lookback: int = 120) -> list[pd.Timestamp]:
    """Dates where daily NH-NL crosses above the daily New Lows line (ch.10:
    act on the SECOND crossing, the "double helix")."""
    spread = (daily_nhnl - daily_nl).dropna().tail(lookback)
    above = spread > 0
    crossed = above & ~above.shift(fill_value=False)
    return list(spread.index[crossed])


def false_breakouts(close: pd.Series, ref_window: int = 90, gap: int = 5,
                    confirm: int = 5, span: int = 180) -> list[dict]:
    """Closes below the prior significant low that are reclaimed within a few
    sessions -- Elder's favorite bottom pattern at the index level."""
    events = []
    start = max(ref_window + gap, len(close) - span)
    for i in range(start, len(close)):
        ref = close.iloc[i - ref_window:i - gap].min()
        if close.iloc[i] < ref:
            recovery = close.iloc[i + 1:i + 1 + confirm]
            reclaimed = recovery[recovery > ref]
            if len(reclaimed):
                events.append({
                    "break_date": close.index[i], "close": float(close.iloc[i]),
                    "ref_low": float(ref), "depth": float(close.iloc[i] / ref - 1),
                    "reclaim_date": reclaimed.index[0],
                })
    return events


def classify(breadth: pd.DataFrame, index_close: pd.Series | None) -> dict:
    """Deterministic P0-P6/PX read. S3/S4 structure still needs a human check."""
    weekly = breadth["weekly_ratio"].resample("W-FRI").last().dropna()
    weekly_nh = breadth["nh"].resample("W-FRI").sum().reindex(weekly.index)
    weekly_nl = breadth["nl"].resample("W-FRI").sum().reindex(weekly.index)
    reasons: list[str] = []

    if len(weekly) < 8:
        return {"state": "NEUTRAL", "label": STATE_LABELS["NEUTRAL"],
                "reasons": ["周线样本不足 8 周，无法判定"]}

    latest = float(weekly.iloc[-1])
    caps = weekly[weekly <= RATIO_CAPITULATION]

    if latest <= RATIO_CAPITULATION:
        reasons.append(f"本周比率 {latest:.3f} ≤ 投降线 {RATIO_CAPITULATION}")
        return {"state": "P1", "label": STATE_LABELS["P1"], "reasons": reasons}

    confirm_recent = weekly.iloc[-4:][weekly.iloc[-4:] >= RATIO_BULL_CONFIRM]
    if len(confirm_recent):
        reasons.append(f"近 4 周内比率 ≥ 确认线 {RATIO_BULL_CONFIRM}"
                       f"（{confirm_recent.index[-1].date()}）")
        return {"state": "P5", "label": STATE_LABELS["P5"], "reasons": reasons}

    if len(caps) and caps.index[-1] >= weekly.index[max(0, len(weekly) - 26)]:
        cap_date = caps.index[-1]
        after = weekly.loc[cap_date:]
        if after.max() < 0:
            reasons.append(f"{cap_date.date()} 投降后尚未回正")
            return {"state": "P1", "label": STATE_LABELS["P1"], "reasons": reasons}
        reasons.append(f"{cap_date.date()} 投降，其后已回正（S2）")
        divergence = None
        if index_close is not None:
            weekly_price = index_close.resample("W-FRI").last().dropna()
            divergence = divergence_check(weekly, weekly_price)
        if divergence and divergence["second"]["trough_date"] >= cap_date:
            reasons.append("投降后出现有效底背离（S3）")
            crossings = double_helix_crossings(breadth["daily_nhnl"], breadth["nl"])
            second_cross = [d for d in crossings
                            if d >= divergence["second"]["trough_date"]]
            if len(second_cross) >= 2:
                reasons.append(f"日线双螺旋二次金叉 {second_cross[1].date()}")
                return {"state": "P4", "label": STATE_LABELS["P4"], "reasons": reasons}
            return {"state": "P3", "label": STATE_LABELS["P3"], "reasons": reasons}
        return {"state": "P2", "label": STATE_LABELS["P2"], "reasons": reasons}

    nh_dried = (weekly_nh.iloc[-3:] == 0).all()
    if nh_dried:
        reasons.append("连续 ≥3 周零新高（新高枯竭）")
        if (weekly_nl.iloc[-3:] > 0).any():
            reasons.append("近 3 周已出现新低（溃逃开始）")
            return {"state": "P0", "label": STATE_LABELS["P0"], "reasons": reasons}
        reasons.append("但新低仍为零（垫子厚，未到恐慌）")
        return {"state": "PX", "label": STATE_LABELS["PX"], "reasons": reasons}

    confirm_26w = weekly.iloc[-26:][weekly.iloc[-26:] >= RATIO_BULL_CONFIRM]
    if len(confirm_26w):
        reasons.append(f"近 26 周内有宽度牛市确认（最近 {confirm_26w.index[-1].date()}），"
                       "当前宽度回落但未枯竭")
        return {"state": "P6", "label": STATE_LABELS["P6"], "reasons": reasons}

    reasons.append("无近期投降、确认或枯竭事件")
    return {"state": "NEUTRAL", "label": STATE_LABELS["NEUTRAL"], "reasons": reasons}


def load_universe(args: argparse.Namespace) -> tuple[list[str], str | None, str]:
    if args.preset:
        if args.preset not in PRESETS:
            reason = PRESET_ERRORS.get(args.preset) or PRESET_ERRORS.get("registry")
            raise SystemExit(f"error: {reason}" if reason else
                             f"error: unknown preset {args.preset!r}; "
                             f"choose from {', '.join(sorted(PRESETS))}")
        preset = PRESETS[args.preset]
        label = (args.label or preset["label"]).strip().upper()
        return preset["tickers"], preset["index"], label
    if not args.tickers_file:
        raise SystemExit("error: provide --preset or --tickers-file")
    tickers = daily_bars.load_ticker_list(Path(args.tickers_file))
    if not tickers:
        raise SystemExit(f"error: no tickers found in {args.tickers_file}")
    label = (args.label or "CUSTOM").strip().upper()
    return tickers, args.index_symbol, label


def load_cached_prices(args: argparse.Namespace,
                       tickers: list[str]) -> tuple[pd.DataFrame, pd.Series, list[str]]:
    """Closes from the shared pool, cut at the last sufficiently covered session.

    Returns notes for everything a reader should know about the inputs.
    """
    code = PRESETS[args.preset]["label"]
    fetch_hint = f"market-data-router/scripts/daily_bars.py fetch --code {code}"
    pool = daily_bars.load_closes(tickers, start=args.start, end=args.as_of)
    cutoff = daily_bars.coverage_cutoff(pool, args.min_coverage)
    if cutoff is None:
        raise SystemExit(
            f"error: {cache_paths.daily_bars_dir()} 中 {code} 的成分股日线覆盖率从未达到 "
            f"{args.min_coverage:.0%}（共 {len(tickers)} 只，缺文件 {len(pool.missing)}，过期 {len(pool.stale)}）；"
            f"请先运行 {fetch_hint}，或改用 --online / --prices-file")

    index_path = Path(args.index_file) if args.index_file else cache_paths.index_close_path(code)
    if not index_path.exists():
        raise SystemExit(
            f"error: 缺少指数收盘 {index_path}；底背离判定需要它，"
            f"请先运行 market-data-router/scripts/index_closes.py fetch --code {code}，"
            "或改用 --index-file / --online")
    index_all = read_index_close(index_path).dropna().sort_index().loc[:args.as_of]
    index_close = index_all.loc[:cutoff]
    if index_close.empty:
        raise SystemExit(f"error: {index_path} 在宽度截止日 {cutoff.date()} 之前没有收盘价")

    notes = []
    dropped = pool.closes.index[pool.closes.index > cutoff]
    if len(dropped):
        notes.append(f"成分股覆盖率不足 {args.min_coverage:.0%}，已舍去 {cutoff.date()} 之后的 "
                     f"{len(dropped)} 个交易日（最新 {dropped[-1].date()}）")
    if pool.missing:
        notes.append(f"日线池缺 {len(pool.missing)} 只：{'、'.join(pool.missing)}；补抓：{fetch_hint}")
    if pool.stale:
        notes.append(f"上次抓取失败、沿用旧数据 {len(pool.stale)} 只：{'、'.join(pool.stale)}")
    share = daily_bars.coverage(pool).loc[:cutoff]
    stray = share.index[share < daily_bars.STRAY_COVERAGE]
    if len(stray):
        # One such row would make every absent member ineligible for a whole lookback.
        notes.append(f"已剔除 {len(stray)} 个异常日期（有数据的成分股不足 "
                     f"{daily_bars.STRAY_COVERAGE:.0%}）：{_date_list(stray)}")
    closes = pool.closes.loc[:cutoff].drop(index=stray)
    notes += gap_notes(closes, daily_bars.listed_table(pool).loc[closes.index], args.lookback)
    halted = [s for s in tickers if s not in pool.missing and s not in pool.stale
              and pd.isna(closes[s].iloc[-1]) and closes[s].notna().any()]
    if halted:
        notes.append(f"截止日没有收盘价（停牌或数据滞后）{len(halted)} 只：{'、'.join(halted)}")
    if pool.frozen:
        listed = "、".join(f"{s}（{since} 之后）" for s, since in pool.frozen.items())
        notes.append(f"连续无成交且价格未变（停牌或 Yahoo 停更，请核对）{len(pool.frozen)} 只：{listed}")
    if index_all.index[-1] > cutoff:
        notes.append(f"指数收盘已到 {index_all.index[-1].date()}，按宽度截止日 {cutoff.date()} 截断")
    if index_close.index[-1] < cutoff:
        notes.append(f"指数收盘只到 {index_close.index[-1].date()}，早于宽度截止日 {cutoff.date()}")
    return closes, index_close, notes


def _date_list(dates: pd.DatetimeIndex, limit: int = 5) -> str:
    shown = "、".join(str(d.date()) for d in dates[-limit:])
    return shown if len(dates) <= limit else f"{shown} 等"


def gap_notes(closes: pd.DataFrame, listed: pd.DataFrame, lookback: int) -> list[str]:
    """Members with enough history that a missing close still makes ineligible.

    One gap excludes a member for the next ``lookback`` sessions, so the sample
    can shrink long after the gap, and without any sign on the cutoff date.
    """
    has_close = closes.notna()
    unbroken = has_close.rolling(lookback).sum().shift(1) == lookback
    seasoned = listed.shift(lookback, fill_value=False)
    lost = seasoned & has_close & ~unbroken
    notes = []
    now = list(closes.columns[lost.iloc[-1]])
    if now:
        notes.append(f"截止日有 {len(now)} 只因近 {lookback} 个交易日中间缺数据而不可判："
                     f"{'、'.join(now)}")
    count = lost.sum(axis=1)
    past = count[count > (1 - daily_bars.MIN_COVERAGE) * seasoned.sum(axis=1)].iloc[:-1]
    if len(past):
        notes.append(f"历史上有 {len(past)} 个交易日因中间缺数据明显减少可判家数（最多 "
                     f"{past.max()} 只，{past.index[0].date()} 至 {past.index[-1].date()}）")
    return notes


def read_index_close(path: str | Path) -> pd.Series:
    return pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0].astype(float)


def load_prices(args: argparse.Namespace, tickers: list[str],
                index_symbol: str | None) -> tuple[pd.DataFrame, pd.Series | None]:
    if args.prices_file:
        px = pd.read_csv(args.prices_file, index_col=0, parse_dates=True)
        index_close = None
        if args.index_file:
            index_close = read_index_close(args.index_file)
        return px.astype(float), index_close
    import yfinance as yf  # network path only

    index_close = None
    if args.preset:  # first: without it the members are not worth downloading
        raw, reason = index_closes.download_with_retries(PRESETS[args.preset]["entry"])
        index_close = raw.dropna().loc[args.start:] if reason is None else raw
        if index_close.empty:
            raise SystemExit(f"error: 没有抓到 {args.preset.upper()} 的指数收盘"
                             f"（{reason or '返回为空'}），请稍后重试")
    px = yf.download(tickers, start=args.start, auto_adjust=True,
                     progress=False)["Close"]
    if index_symbol and not args.preset:
        raw = yf.download(index_symbol, start=args.start, auto_adjust=True,
                          progress=False)["Close"]
        index_close = raw.iloc[:, 0] if isinstance(raw, pd.DataFrame) else raw
        index_close = index_close.dropna()
    return px, index_close


def render_markdown(result: dict) -> str:
    lines = [
        f"# NH-NL 宽度状态机：{result['label']}（截至 {result['asof']}）",
        "",
        f"- 样本：{result['n_universe']} 只（当日可判 {result['n_eligible']} 只），"
        f"口径：{result['lookback']} 日新高/新低，周线 = 日值 5 日求和",
        f"- 阈值（比率 | 折算家次）：投降 {RATIO_CAPITULATION} | "
        f"{result['thresholds']['capitulation']:.0f}；历史极限 {RATIO_FLOOR} | "
        f"{result['thresholds']['floor']:.0f}；宽度牛市确认 +{RATIO_BULL_CONFIRM} | "
        f"+{result['thresholds']['bull_confirm']:.0f}",
        *(f"- 数据提示：{note}" for note in result.get("data_notes", [])),
        "",
        f"## 状态判定：{result['state']} — {result['state_label']}",
        "",
    ]
    lines += [f"- {reason}" for reason in result["reasons"]]
    lines += ["", "## 近 8 周宽度", "", "| 周 | 周NH | 周NL | 比率 | 指数收盘 |",
              "|---|---|---|---|---|"]
    for row in result["recent_weeks"]:
        lines.append(f"| {row['week']} | {row['nh']} | {row['nl']} | "
                     f"{row['ratio']:.3f} | {row['index_close']} |")
    lines += ["", "## 历史事件（窗口内）", ""]
    lines.append("- 投降周（S1）：" + (
        "、".join(f"{e['week']}（{e['ratio']:.3f}）" for e in result["capitulations"])
        if result["capitulations"] else "无"))
    lines.append("- 宽度牛市确认区间：" + (
        "、".join(f"{e['start']}~{e['end']}（峰值 {e['peak']:.3f}）"
                  for e in result["bull_confirms"]) if result["bull_confirms"] else "无"))
    divergence = result.get("divergence")
    lines.append("- 有效底背离（S3）：" + (
        f"{divergence['first_trough_date']}（{divergence['first_trough']:.3f}）→ "
        f"{divergence['second_trough_date']}（{divergence['second_trough']:.3f}），"
        "期间已回正" if divergence else "无（结构需人工复核）"))
    lines.append("- 日线双螺旋金叉（近 120 交易日）：" + (
        "、".join(result["double_helix"]) if result["double_helix"] else "无"))
    if result.get("index"):
        idx = result["index"]
        lines += [
            "", "## 指数层读数", "",
            f"- 收盘 {idx['close']:.2f}，距 52 周高 {idx['off_high']:+.1%}，"
            f"距 52 周低 {idx['off_low']:+.1%}",
            f"- 周线 Impulse（近 6 根，末根或为进行中一周）：{idx['weekly_impulse']}",
            f"- 日线 Impulse（近 8 根）：{idx['daily_impulse']}",
            f"- 日线价值区 13/26EMA：{idx['ema13']:.0f}/{idx['ema26']:.0f}；"
            f"包络 ±{idx['envelope_pct']:.1%} → [{idx['env_low']:.0f}, {idx['env_high']:.0f}]",
            "- 假突破扫描（近 180 交易日）：" + (
                "、".join(f"{e['break_date']} 破 {e['ref_low']:.0f}"
                          f"（{e['depth']:+.1%}）→ {e['reclaim_date']} 收复"
                          for e in idx["false_breakouts"])
                if idx["false_breakouts"] else "无"),
        ]
    lines += ["", "## 人工复核项", "",
              "- 边界说明：指数价格牛熊判定以 `monitor-index-cycle` 为主；本状态机仅反映成分股内部宽度与顶底拐点信号；",
              "- S3 背离结构与 S4 末跌缩量需对照周线图人工确认；",
              "- 样本 <100 时单周噪音大，一家权重高，勿把单周读数当信号；",
              "- 现成分回溯有幸存者偏差；阈值为按样本数等比换算的操作化取值。"]
    return "\n".join(lines)


def run(argv: list[str] | None = None) -> str:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--preset", type=str.lower, metavar="CODE",
                        help=f"registered index ({', '.join(sorted(PRESETS))}); reads the shared caches by default")
    parser.add_argument("--tickers-file", help="text file, one ticker per line, # comments")
    parser.add_argument("--index-symbol", help="benchmark symbol for index-level reads")
    parser.add_argument("--label", help="label used in headings/report names")
    parser.add_argument("--start", default="2021-01-01")
    parser.add_argument("--as-of", help="truncate data after this date (YYYY-MM-DD)")
    parser.add_argument("--lookback", type=int, default=252)
    parser.add_argument("--prices-file", help="offline wide CSV of closes (Date + tickers)")
    parser.add_argument("--index-file", help="offline CSV: date,close for the index")
    parser.add_argument("--online", action="store_true",
                        help="with --preset: download instead of reading the caches")
    parser.add_argument("--min-coverage", type=float, default=daily_bars.MIN_COVERAGE,
                        help="share of members needed on the breadth cutoff date (cache mode)")
    parser.add_argument("--cache-dir", nargs="?", const=str(cache_paths.nhnl_dir()),
                        help="write the daily breadth series CSV; without a value, "
                             "to nhnl/ in the shared cache root")
    parser.add_argument("--format", choices=["markdown", "json"], default="markdown")
    args = parser.parse_args(argv)

    tickers, index_symbol, label = load_universe(args)
    data_notes = None
    if args.preset and not (args.prices_file or args.online):
        px, index_close, data_notes = load_cached_prices(args, tickers)
    else:
        px, index_close = load_prices(args, tickers, index_symbol)
    if args.as_of:
        px = px.loc[:args.as_of]
        if index_close is not None:
            index_close = index_close.loc[:args.as_of]

    breadth = compute_breadth(px, args.lookback)
    valid = breadth.dropna(subset=["weekly_ratio"])
    if valid.empty:
        raise SystemExit("error: not enough history for the lookback window")
    if args.cache_dir:
        out = breadth.copy()
        if index_close is not None:
            out = out.join(index_close.rename("index_close"))
        cache_paths.write_atomic(Path(args.cache_dir) / f"nhnl_daily_{label}.csv", out.to_csv())

    weekly = valid["weekly_ratio"].resample("W-FRI").last().dropna()
    weekly_nh = valid["nh"].resample("W-FRI").sum().reindex(weekly.index)
    weekly_nl = valid["nl"].resample("W-FRI").sum().reindex(weekly.index)
    weekly_px = (index_close.resample("W-FRI").last().reindex(weekly.index)
                 if index_close is not None else None)

    state = classify(valid, index_close)
    n_universe = px.shape[1]

    confirms = weekly >= RATIO_BULL_CONFIRM
    confirm_runs = []
    if confirms.any():
        groups = (confirms != confirms.shift()).cumsum()
        for _, chunk in weekly[confirms].groupby(groups[confirms]):
            confirm_runs.append({"start": str(chunk.index[0].date()),
                                 "end": str(chunk.index[-1].date()),
                                 "peak": float(chunk.max())})

    divergence = None
    if weekly_px is not None:
        raw_div = divergence_check(weekly, weekly_px.dropna())
        if raw_div:
            divergence = {
                "first_trough": float(raw_div["first"]["trough"]),
                "first_trough_date": str(raw_div["first"]["trough_date"].date()),
                "second_trough": float(raw_div["second"]["trough"]),
                "second_trough_date": str(raw_div["second"]["trough_date"].date()),
            }

    result = {
        "label": label,
        "asof": str(valid.index[-1].date()),
        "n_universe": n_universe,
        "n_eligible": int(valid["n_eligible"].iloc[-1]),
        "lookback": args.lookback,
        "thresholds": abs_thresholds(n_universe),
        "state": state["state"],
        "state_label": state["label"],
        "reasons": state["reasons"],
        "recent_weeks": [
            {"week": str(dt.date()), "nh": int(weekly_nh.loc[dt]),
             "nl": int(weekly_nl.loc[dt]), "ratio": float(weekly.loc[dt]),
             "index_close": (f"{weekly_px.loc[dt]:.2f}"
                             if weekly_px is not None and pd.notna(weekly_px.loc[dt])
                             else "-")}
            for dt in weekly.index[-8:]],
        "capitulations": [{"week": str(dt.date()), "ratio": float(v)}
                          for dt, v in weekly[weekly <= RATIO_CAPITULATION].items()],
        "bull_confirms": confirm_runs,
        "divergence": divergence,
        "double_helix": [str(d.date()) for d in
                         double_helix_crossings(valid["daily_nhnl"], valid["nl"])],
    }

    if data_notes is not None:
        result["data_notes"] = data_notes

    if index_close is not None and len(index_close):
        close = index_close.dropna()
        e13, e26 = ema(close, 13), ema(close, 26)
        deviation = (close / e26 - 1).abs().rolling(100).quantile(0.95)
        dev_last = float(deviation.iloc[-1]) if pd.notna(deviation.iloc[-1]) else 0.0
        hi52, lo52 = close.rolling(252).max(), close.rolling(252).min()
        weekly_close = close.resample("W-FRI").last().dropna()
        result["index"] = {
            "close": float(close.iloc[-1]),
            "off_high": float(close.iloc[-1] / hi52.iloc[-1] - 1),
            "off_low": float(close.iloc[-1] / lo52.iloc[-1] - 1),
            "weekly_impulse": list(impulse(weekly_close).iloc[-6:]),
            "daily_impulse": list(impulse(close).iloc[-8:]),
            "ema13": float(e13.iloc[-1]),
            "ema26": float(e26.iloc[-1]),
            "envelope_pct": dev_last,
            "env_low": float(e26.iloc[-1] * (1 - dev_last)),
            "env_high": float(e26.iloc[-1] * (1 + dev_last)),
            "false_breakouts": [{**e, "break_date": str(e["break_date"].date()),
                                 "reclaim_date": str(e["reclaim_date"].date())}
                                for e in false_breakouts(close)],
        }

    if args.format == "json":
        return json.dumps(result, ensure_ascii=False, indent=2, default=str)
    return render_markdown(result)


if __name__ == "__main__":
    print(run(sys.argv[1:]))

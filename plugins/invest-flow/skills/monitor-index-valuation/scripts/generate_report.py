#!/usr/bin/env python3
"""Generate an index valuation price-sensitivity report.

Given an index valuation multiple (default TTM P/E) plus either a dated
historical series or percentile anchor points, compute how a set of
index-price moves shift the multiple and its trailing-window percentiles, then
render a Chinese Markdown report.

Core method (matches the skill's methodology):
  new multiple = base multiple * (1 + price_move)   # earnings held constant
  percentile   = share of the trailing-window observations strictly below it

Series mode reads the shared index valuation cache
(``market-data-router/scripts/index_valuation.py``), so the percentile
definition, window arithmetic and minimum sample size are identical to
monitor-index-cycle. Each window (default 5 and 10 years) gets its own column.
Anchor mode interpolates over supplied quantile anchors for one window.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

SHARED_DIR = Path(__file__).resolve().parents[2] / "market-data-router" / "scripts"
sys.path.insert(0, str(SHARED_DIR))

import index_valuation as iv  # noqa: E402


DEFAULT_MOVES = "0.10,0.05,-0.05,-0.10"
DEFAULT_METRIC = "TTM P/E"
DEFAULT_WINDOWS = "10"
DEFAULT_ANCHOR_WINDOW = "10年"
DEFAULT_ALT_METRIC = "P/B"
PLACEHOLDER = "待填写"
NO_ALT_RULER = (
    "未提供。非强周期指数可省略；重资产周期指数（银行/资源/传统制造）可并列 P/B，"
    "科技与半导体等轻资产周期指数优先并列 Forward P/E 或 P/S（P/B 受轻资产化与回购影响，"
    "仅作辅助参考，不得单凭 P/B 历史分位推翻 P/E）。"
)
NO_INDEX_CLOSE = "未提供（建议传入 `--index-close` 以便核对 ±5% 重跑阈值与点位对照）"


def parse_date(value: str) -> date:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid date '{value}'. Use YYYY-MM-DD."
        ) from exc


def parse_moves(value: str) -> list[float]:
    """Parse a comma list of fractional price moves; always include 0.0."""
    moves = []
    for token in value.split(","):
        token = token.strip()
        if not token:
            continue
        moves.append(float(token))
    moves.append(0.0)
    # Descending so positive moves sit on top, 现在 in the middle, negatives below.
    return sorted(set(moves), reverse=True)


def parse_windows(value: str) -> list[float]:
    """Comma list of trailing-window years; 0 means full history."""
    windows = []
    for token in value.split(","):
        token = token.strip()
        if not token:
            continue
        years = float(token)
        if years < 0:
            raise argparse.ArgumentTypeError("window years must be >= 0")
        if years not in windows:
            windows.append(years)
    if not windows:
        raise argparse.ArgumentTypeError("need at least one window")
    return windows


def parse_anchors(value: str) -> list[tuple[float, float]]:
    """Parse "pe:pct,pe:pct,..." anchors, sorted ascending by multiple."""
    anchors: list[tuple[float, float]] = []
    for token in value.split(","):
        token = token.strip()
        if not token:
            continue
        if ":" not in token:
            raise argparse.ArgumentTypeError(
                f"Invalid anchor '{token}'. Use multiple:percentile, e.g. 159.29:80."
            )
        pe_str, pct_str = token.split(":", 1)
        anchors.append((float(pe_str), float(pct_str)))
    if len(anchors) < 2:
        raise argparse.ArgumentTypeError("Need at least two anchors for interpolation.")
    return sorted(anchors, key=lambda item: item[0])


def interp_percentile(value: float, anchors: list[tuple[float, float]]) -> float:
    """Piecewise-linear percentile from ascending (multiple, percentile) anchors."""
    xs = [item[0] for item in anchors]
    ys = [item[1] for item in anchors]
    if value <= xs[0]:
        return ys[0]
    if value >= xs[-1]:
        return ys[-1]
    for i in range(1, len(xs)):
        if value <= xs[i]:
            x0, x1 = xs[i - 1], xs[i]
            y0, y1 = ys[i - 1], ys[i]
            if x1 == x0:
                return y1
            return y0 + (value - x0) / (x1 - x0) * (y1 - y0)
    return ys[-1]


def empirical_percentile(value: float, series: list[float]) -> float:
    """Shared definition: share of observations strictly below ``value``."""
    return iv.percentile_rank(value, series)


# --------------------------------------------------------------------------
# Percentile sources
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Column:
    """One percentile column: a window label plus a lookup for any multiple."""

    label: str
    lookup: object  # callable: float -> float | None


def series_columns(series: iv.Series, cutoff: date,
                   windows: list[float]) -> list[Column]:
    columns = []
    for years in windows:
        probe = iv.windowed_percentile(series.values[-1], series, cutoff, years)
        label = iv.window_label(years, probe)

        def lookup(value: float, years: float = years) -> float | None:
            ranked = iv.windowed_percentile(value, series, cutoff, years)
            return ranked.percentile if ranked else None

        columns.append(Column(label, lookup))
    return columns


def anchor_columns(anchors: list[tuple[float, float]] | None, window: str) -> list[Column]:
    if anchors is None:
        return [Column(window, lambda value: None)]
    return [Column(window, lambda value: interp_percentile(value, anchors))]


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def move_label(move: float, cutoff: date) -> str:
    if abs(move) < 1e-9:
        return f"现在 {cutoff.isoformat()}"
    sign = "+" if move > 0 else "−"
    return f"指数 {sign}{abs(move) * 100:.0f}%"


def build_table(
    base: float,
    moves: list[float],
    cutoff: date,
    metric: str,
    columns: list[Column],
    current_override: float | None = None,
    index_close: float | None = None,
) -> tuple[str, list[float | None]]:
    """Sensitivity table with one percentile + delta column pair per window."""
    current = [current_override if current_override is not None and i == 0
               else column.lookup(base) for i, column in enumerate(columns)]

    has_close = index_close is not None
    close_header = " 对应点位 |" if has_close else ""
    close_align = ":----:|" if has_close else ""
    header = f"| 情景 |{close_header} {metric} |" + "".join(
        f" {column.label}分位 | 较现在 |" for column in columns
    )
    align = f"|:----:|{close_align}:----:|" + ":----:|:----:|" * len(columns)
    lines = [header, align]
    for move in moves:
        value = base * (1 + move)
        is_now = abs(move) < 1e-9
        label, pe_cell = move_label(move, cutoff), f"{value:.1f}"
        close_cell = f"{index_close * (1 + move):,.2f}" if has_close else ""
        cells = []
        for column, now_pct in zip(columns, current):
            pct = now_pct if is_now else column.lookup(value)
            if pct is None:
                cells += [PLACEHOLDER, PLACEHOLDER if not is_now else "—"]
                continue
            pct_cell = f"{pct:.1f}%"
            if is_now:
                cells += [f"**{pct_cell}**", "—"]
            else:
                delta = PLACEHOLDER if now_pct is None else f"{pct - now_pct:+.1f}pt"
                cells += [pct_cell, delta]
        if is_now:
            label, pe_cell = f"**{label}**", f"**{pe_cell}**"
            if has_close:
                close_cell = f"**{close_cell}**"
        prefix = f"| {label} | {close_cell} | {pe_cell} | " if has_close else f"| {label} | {pe_cell} | "
        lines.append(prefix + " | ".join(cells) + " |")
    return "\n".join(lines), current


def current_text(columns: list[Column], current: list[float | None]) -> str:
    parts = []
    for column, pct in zip(columns, current):
        parts.append(f"{column.label} {PLACEHOLDER if pct is None else f'{pct:.1f}%'}")
    return "；".join(parts)


def method_text(series: iv.Series | None, anchors) -> str:
    if series is not None:
        return (f"{len(series)} 点历史序列经验分位（窗口内严格低于该值的观测占比，"
                f"窗口内少于 {iv.MIN_OBSERVATIONS} 个观测不给分位；"
                "与 monitor-index-cycle 共用同一定义）")
    if anchors is not None:
        return "分位锚点分段线性插值(顶/底部区间较粗略)"
    return PLACEHOLDER


def slugify(value: str) -> str:
    value = re.sub(r"\s+", "-", value.strip())
    value = re.sub(r"[^\w一-鿿.-]", "-", value)
    value = re.sub(r"-{2,}", "-", value).strip("-._")
    return value or "index"


def find_unique_path(base_path: Path) -> Path:
    if not base_path.exists():
        return base_path
    stem, suffix, parent = base_path.stem, base_path.suffix, base_path.parent
    index = 1
    while True:
        candidate = parent / f"{stem}({index}){suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def render_template(template_text: str, replacements: dict[str, str]) -> str:
    rendered = template_text
    for placeholder, replacement in replacements.items():
        rendered = rendered.replace(placeholder, replacement)
    return rendered


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class AltRuler:
    series: iv.Series
    metric: str
    source: str


def resolve_cutoff(series: iv.Series, report_date: date) -> tuple[date, float]:
    latest = series.latest(report_date)
    if latest is None:
        raise ValueError(f"No series observation on or before {report_date}.")
    return latest


def create_report(
    *,
    index_name: str,
    code: str,
    source: str | None,
    metric: str,
    base: float | None,
    moves: list[float],
    report_date: date,
    output_dir: Path,
    template_path: Path,
    window: str = DEFAULT_ANCHOR_WINDOW,
    windows: list[float] | None = None,
    anchors: list[tuple[float, float]] | None = None,
    series: iv.Series | None = None,
    current_pct: float | None = None,
    alt: AltRuler | None = None,
    index_close: float | None = None,
) -> Path:
    index_name = index_name.strip()
    if not index_name:
        raise ValueError("Index name cannot be empty.")
    if not moves:
        raise ValueError("Need at least one price move.")
    if index_close is not None and index_close <= 0:
        raise ValueError("Index close must be positive.")
    if series is not None and anchors is not None:
        raise ValueError("Use either a series or anchors, not both.")
    if series is not None and current_pct is not None:
        raise ValueError(
            "--current-percentile only applies to anchor mode; with a series the "
            "current percentile is computed from the series itself."
        )
    if not (source or "").strip():
        raise ValueError("Data source/caliber is required (pass --source or use a cached series with metadata).")
    if not template_path.exists():
        raise FileNotFoundError(f"Template not found: {template_path}")

    if series is not None:
        cutoff, latest = resolve_cutoff(series, report_date)
        if base is None:
            base = latest
        columns = series_columns(series, cutoff, windows or parse_windows(DEFAULT_WINDOWS))
    else:
        cutoff = report_date
        columns = anchor_columns(anchors, window)
    if base is None or base <= 0:
        raise ValueError("Base multiple must be positive.")

    table, current = build_table(base, moves, cutoff, metric, columns, current_pct, index_close)

    alt_text = NO_ALT_RULER
    if alt is not None:
        alt_cutoff, alt_base = resolve_cutoff(alt.series, report_date)
        alt_columns = series_columns(alt.series, alt_cutoff,
                                     windows or parse_windows(DEFAULT_WINDOWS))
        alt_table, alt_current = build_table(alt_base, moves, alt_cutoff, alt.metric, alt_columns,
                                             index_close=index_close)
        alt_text = "\n".join([
            f"- 指标：{alt.metric}；数据源 / 口径：{alt.source}",
            f"- 当前值：{alt_base:.2f}（{alt_cutoff.isoformat()}）；当前分位：{current_text(alt_columns, alt_current)}",
            "",
            alt_table,
        ])

    normalized_code = code.strip().upper()
    close_text = f"{index_close:,.2f}（{cutoff.isoformat()}）" if index_close is not None else NO_INDEX_CLOSE
    replacements = {
        "{{指数名}}": index_name,
        "{{代码}}": normalized_code or "—",
        "{{数据源}}": source.strip(),
        "{{指标}}": metric.strip(),
        "{{窗口}}": "/".join(column.label for column in columns),
        "{{分析日期}}": report_date.isoformat(),
        "{{分析日期中文}}": report_date.strftime("%Y年%m月%d日"),
        "{{数据截至}}": cutoff.isoformat(),
        "{{基准收盘}}": close_text,
        "{{基准值}}": f"{base:.1f}",
        "{{当前分位}}": current_text(columns, current),
        "{{分位方法}}": method_text(series, anchors),
        "{{敏感性表格}}": table,
        "{{第二把尺}}": alt_text,
    }
    report_body = render_template(template_path.read_text(encoding="utf-8"), replacements)

    output_dir.mkdir(parents=True, exist_ok=True)
    slug = slugify(normalized_code or index_name)
    filename = f"monitor-index-valuation-{slug}-{report_date.isoformat()}.md"
    output_path = find_unique_path(output_dir / filename)
    output_path.write_text(report_body, encoding="utf-8")
    return output_path


def load_cached(path_text: str, column: str | None, as_of: date) -> tuple[iv.Series, str | None]:
    path = Path(path_text).expanduser().resolve()
    series = iv.load_series(path, column, as_of=as_of)
    if not len(series):
        raise ValueError(f"No usable observations in {path}.")
    meta = iv.meta_for_series_file(path)
    metric_key = column or path.stem.rsplit("-", 1)[-1]
    return series, iv.describe_source(meta, metric_key)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate an index valuation price-sensitivity Markdown report."
    )
    parser.add_argument("--index", required=True, help="Index display name, e.g. 科创50 or 纳斯达克100.")
    parser.add_argument("--code", default="", help="Index code, e.g. 000688 or NDX.")
    parser.add_argument("--base", type=float, default=None,
                        help="Current multiple. Series mode defaults to the latest observation; required for anchors.")
    parser.add_argument("--metric", default=DEFAULT_METRIC, help=f"Multiple label. Default: {DEFAULT_METRIC}.")
    parser.add_argument("--source", default=None,
                        help="Data source/caliber label. Series mode defaults to the cache metadata.")
    parser.add_argument("--moves", default=DEFAULT_MOVES, type=parse_moves, help=f"Comma list of fractional price moves. Default: {DEFAULT_MOVES}.")
    parser.add_argument("--series-file", default="",
                        help="Dated CSV (date,value), e.g. output/cache/market-data/index-valuation/NDX-pe.csv.")
    parser.add_argument("--series-column", default=None, help="Value column (default: first non-date column).")
    parser.add_argument("--windows", default=DEFAULT_WINDOWS, type=parse_windows,
                        help=f"Series mode: comma list of trailing-window years, 0 = full history. Default: {DEFAULT_WINDOWS}.")
    parser.add_argument("--anchors", default="", help='Percentile anchors "multiple:pct,...", e.g. "36.31:0,83.91:50,263.72:100".')
    parser.add_argument("--window", default=DEFAULT_ANCHOR_WINDOW, help=f"Anchor mode window label. Default: {DEFAULT_ANCHOR_WINDOW}.")
    parser.add_argument("--current-percentile", default=None, type=float, help="Anchor mode only: vendor-reported current percentile.")
    parser.add_argument("--alt-series-file", default="", help="Second ruler for cyclical indices (P/B for heavy-asset; Forward P/E or P/S preferred for tech/semis).")
    parser.add_argument("--alt-series-column", default=None)
    parser.add_argument("--alt-metric", default=DEFAULT_ALT_METRIC, help=f"Second ruler label. Default: {DEFAULT_ALT_METRIC}.")
    parser.add_argument("--index-close", type=float, default=None,
                        help="Optional benchmark index close at the valuation cutoff; records baseline close and adds an index-level column.")
    parser.add_argument("--date", type=parse_date, default=date.today(), help="Analysis date YYYY-MM-DD. Defaults to today.")
    parser.add_argument("--output-dir", default="./output/monitor", help="Output directory for the report.")
    parser.add_argument("--template", default="", help="Optional custom template path.")
    args = parser.parse_args()

    anchors = parse_anchors(args.anchors) if args.anchors else None
    series = None
    source = args.source
    if args.series_file:
        series, cached_source = load_cached(args.series_file, args.series_column, args.date)
        source = source or cached_source

    alt = None
    if args.alt_series_file:
        alt_series, alt_source = load_cached(args.alt_series_file, args.alt_series_column, args.date)
        alt = AltRuler(alt_series, args.alt_metric, alt_source or source or PLACEHOLDER)

    script_dir = Path(__file__).resolve().parent
    default_template = script_dir.parent / "references" / "report-template.md"
    template_path = Path(args.template).expanduser().resolve() if args.template else default_template

    try:
        output_path = create_report(
            index_name=args.index,
            code=args.code,
            source=source,
            metric=args.metric,
            base=args.base,
            moves=args.moves,
            report_date=args.date,
            output_dir=Path(args.output_dir).expanduser().resolve(),
            template_path=template_path,
            window=args.window,
            windows=args.windows,
            anchors=anchors,
            series=series,
            current_pct=args.current_percentile,
            alt=alt,
            index_close=args.index_close,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"error: {exc}") from exc
    print(output_path)


if __name__ == "__main__":
    main()

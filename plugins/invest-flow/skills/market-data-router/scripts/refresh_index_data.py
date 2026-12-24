#!/usr/bin/env python3
"""Refresh everything the index monitors read, for all or some registered indices.

Runs the three shared data scripts in turn: index closes (``index_closes``),
constituent daily bars (``daily_bars``, each security once) and index valuations
(``index_valuation``, at most once a week unless ``--force``). It only refreshes
data; cycles, breadth and reports are built by the monitor skills.

The terminal gets a short summary. Every problem and notice, and whatever the
vendor libraries print, is appended to ``{cache root}/refresh-index-data.log``.

The cache stays locked for the whole run, so no other refresh can get in between
two steps.

Exit codes: 0 = all data in order; 1 = something failed, is stale or is behind;
2 = another refresh is writing to the same cache, so this one fetched nothing.
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Callable, TextIO, TypeVar

import cache_paths
import daily_bars
import index_closes
import index_valuation

LOG_NAME = "refresh-index-data.log"
MAX_LISTED = 5  # problems shown per kind of data; the log has them all
VALUATION_OLD_DAYS = 14  # monitor-market-regime calls older valuations out of date

CLOSES, BARS, VALUATION = "指数收盘", "成分股日线", "估值"
Problems = dict[str, dict[str, list[str]]]  # kind of data -> problem -> index codes
T = TypeVar("T")


def run_step(title: str, log: TextIO, step: Callable[[], T]) -> T:
    """Run one fetch with the output of the vendor libraries sent to the log."""
    print(f"正在刷新{title}…", flush=True)
    log.write(f"-- {title}\n")
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        return step()


def valuation_cell(code: str, cache_dir: Path, today: date) -> str:
    try:
        end = index_valuation.metric_info(cache_dir, code, "pe").get("end")
    except ValueError:  # the refresh has already listed it as a problem
        return "无法读取"
    if not end:
        return "无"
    old = (today - date.fromisoformat(end)).days > VALUATION_OLD_DAYS
    return f"{end}（超过 {VALUATION_OLD_DAYS} 天）" if old else end


def print_problems(problems: Problems) -> None:
    print("需要处理：")
    for kind, found in problems.items():
        for text, codes in list(found.items())[:MAX_LISTED]:
            print(f"  {kind} [{'、'.join(codes)}] {text}")
        if len(found) > MAX_LISTED:
            print(f"  {kind} 另有 {len(found) - MAX_LISTED} 条，见日志")


def refresh_all(entries: list[dict], root: Path, log: TextIO, *, force: bool = False) -> int:
    """Refresh and report; the caller holds the locks of ``root`` and its valuations."""
    symbols = [s for entry in entries for s in daily_bars.constituents(entry)]
    valuation_dir = cache_paths.index_valuation_dir(root)

    closes = run_step(CLOSES, log, lambda: index_closes.refresh(entries, root, locked=True))
    bars = run_step(f"{BARS}（{len(set(symbols))} 只）", log,
                    lambda: daily_bars.refresh(symbols, root, locked=True))
    valuation = run_step(VALUATION, log, lambda: index_valuation.refresh(
        [entry["valuation_code"] for entry in entries], valuation_dir, force=force, locked=True))

    counts = [f"{CLOSES}：更新 {len(closes.updated)} 个，失败 {len(closes.stale)} 个",
              f"{BARS}：更新 {len(bars.updated)} 只，失败 {len(bars.stale)} 只",
              f"{VALUATION}：更新 {len(valuation.updated)} 个，"
              f"跳过 {len(valuation.skipped)} 个（{index_valuation.REFRESH_AFTER_DAYS} 天内已抓取），"
              f"失败 {len(valuation.stale)} 个"]
    cutoffs, problems = ["数据截止日："], {}
    for entry in entries:
        code, val_code = entry["code"], entry["valuation_code"].upper()
        # Only now: closes are judged against the bars that were just fetched.
        reports = {CLOSES: index_closes.report_index(entry, root),
                   BARS: daily_bars.report_index(entry, root)}
        value = valuation_cell(val_code, valuation_dir, date.today())
        cutoffs.append(f"  {code}：收盘 {reports[CLOSES].cutoff or '无'}，"
                       f"日线 {reports[BARS].cutoff or '无'}，估值 {value}")
        found = {kind: report.problems for kind, report in reports.items()}
        found[VALUATION] = valuation.stale.get(val_code, [])
        for kind, texts in found.items():
            for text in texts:
                problems.setdefault(kind, {}).setdefault(text, []).append(code)
        with contextlib.redirect_stdout(log):
            for kind, report in reports.items():
                print(kind, end=" ")
                report.print()
            print(f"{VALUATION} {code}: 截止日 {value}", *found[VALUATION], sep="\n  ")

    print("\n".join([*counts, *cutoffs]))
    log.write("\n".join(counts) + "\n")
    if problems:
        print_problems(problems)
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--code", action="append", help="registered index code, repeatable")
    parser.add_argument("--all", action="store_true", help="every registered index")
    parser.add_argument("--force", action="store_true",
                        help="fetch valuations even when that was done within "
                             f"{index_valuation.REFRESH_AFTER_DAYS} days")
    parser.add_argument("--cache-root", type=Path,
                        help=f"default: ${cache_paths.CACHE_DIR_ENV} or "
                             f"{cache_paths.DEFAULT_CACHE_ROOT}")
    args = parser.parse_args(argv)
    entries = daily_bars.select_entries(args.code, args.all)
    root = args.cache_root or cache_paths.cache_root()
    root.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with (root / LOG_NAME).open("a", encoding="utf-8", buffering=1) as log:
        log.write(f"\n==== {datetime.now().astimezone().isoformat(timespec='seconds')} "
                  f"{' '.join(entry['code'] for entry in entries)}\n")
        try:
            # Both directories, because index_valuation.py locks only its own.
            with (cache_paths.refresh_lock(root),
                  cache_paths.refresh_lock(cache_paths.index_valuation_dir(root))):
                code = refresh_all(entries, root, log, force=args.force)
        except cache_paths.RefreshLocked as exc:
            log.write(f"error: {exc}\n")
            print(f"error: {exc}", file=sys.stderr)
            return 2
        except (OSError, ValueError) as exc:
            log.write(f"error: {exc}\n")
            raise SystemExit(f"error: {exc}") from exc
        log.write(f"exit {code}\n")
    print(f"用时 {time.monotonic() - started:.0f} 秒，明细：{root / LOG_NAME}")
    return code


if __name__ == "__main__":
    sys.exit(main())

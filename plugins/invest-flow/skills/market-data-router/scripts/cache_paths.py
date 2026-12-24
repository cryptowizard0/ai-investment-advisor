"""Location rules shared by every script that reads or writes the index caches.

``INVESTFLOW_CACHE_DIR`` points several worktrees at one market-data cache;
without it the cache stays in ``output/cache/market-data`` under the current
directory.
"""

from __future__ import annotations

import os
from pathlib import Path

CACHE_DIR_ENV = "INVESTFLOW_CACHE_DIR"
DEFAULT_CACHE_ROOT = Path("output/cache/market-data")


def cache_root() -> Path:
    configured = os.environ.get(CACHE_DIR_ENV, "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_CACHE_ROOT


def daily_bars_dir(root: Path | None = None) -> Path:
    return (root or cache_root()) / "daily-bars"


def index_close_path(code: str, root: Path | None = None) -> Path:
    return (root or cache_root()) / "index-cycle" / f"{code.upper()}-close.csv"


def nhnl_dir(root: Path | None = None) -> Path:
    return (root or cache_root()) / "nhnl"


def index_valuation_dir(root: Path | None = None) -> Path:
    return (root or cache_root()) / "index-valuation"

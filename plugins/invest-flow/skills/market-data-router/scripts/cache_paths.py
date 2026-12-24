"""Location and write rules shared by every script that uses the index caches.

``INVESTFLOW_CACHE_DIR`` points several worktrees at one market-data cache;
without it the cache stays in ``output/cache/market-data`` under the current
directory.
"""

from __future__ import annotations

import contextlib
import os
import sys
import tempfile
from pathlib import Path
from typing import Iterator

CACHE_DIR_ENV = "INVESTFLOW_CACHE_DIR"
DEFAULT_CACHE_ROOT = Path("output/cache/market-data")
LOCK_NAME = ".refresh.lock"


class RefreshLocked(RuntimeError):
    """Another refresh is already writing to the same cache root."""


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


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.chmod(tmp, 0o644)  # mkstemp is owner-only; the cache may be shared
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@contextlib.contextmanager
def refresh_lock(root: Path | None = None, *, held: bool = False) -> Iterator[None]:
    """Exclusive, crash-safe lock on a cache directory; fails at once when taken.

    The lock cannot be taken twice, not even by one process: pass ``held`` when
    the caller already has it.
    """
    if held:
        yield
        return
    base = root or cache_root()
    base.mkdir(parents=True, exist_ok=True)
    try:
        import fcntl
    except ImportError:  # Windows: no flock, so do not pretend to be protected
        print("warning: file locking unavailable; do not run two refreshes at once",
              file=sys.stderr)
        yield
        return
    with (base / LOCK_NAME).open("a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RefreshLocked(f"another refresh is writing to {base}") from exc
        yield  # closing the file releases the lock

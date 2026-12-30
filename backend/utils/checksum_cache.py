"""Persistent SHA-256 cache for source scans.

Incremental planning needs a checksum for every source file. Hashing a large
source on every run is very expensive (tens of terabytes take days on small
CPUs), so checksums are cached per absolute path together with the file's
size, mtime (ns) and inode. A cached checksum is reused only when all three
still match; otherwise the file is hashed again and the cache entry replaced.

The cache only influences *planning* (which files are skipped as unchanged).
Files that are written to tape are always hashed again while being staged, so
catalog checksums never come from this cache.

Disable with the environment variable FOSSILSAFE_CHECKSUM_CACHE=0.
"""

import logging
import os
import sqlite3
import time
from typing import Callable, Optional, Tuple

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS checksum_cache (
    path      TEXT PRIMARY KEY,
    size      INTEGER NOT NULL,
    mtime_ns  INTEGER NOT NULL,
    inode     INTEGER NOT NULL,
    algorithm TEXT NOT NULL,
    checksum  TEXT NOT NULL,
    updated   REAL NOT NULL
)
"""


def checksum_cache_enabled() -> bool:
    return os.environ.get("FOSSILSAFE_CHECKSUM_CACHE", "1").strip().lower() not in ("0", "false", "no", "off")


class ChecksumCache:
    """Small SQLite-backed cache. Use as a context manager for one scan."""

    def __init__(self, db_path: str, algorithm: str = "sha256", commit_every: int = 500):
        self.db_path = db_path
        self.algorithm = algorithm
        self.commit_every = max(1, int(commit_every))
        self._conn: Optional[sqlite3.Connection] = None
        self._pending = 0
        self.hits = 0
        self.misses = 0
        self.hashed_bytes = 0

    def __enter__(self) -> "ChecksumCache":
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, timeout=30)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(_SCHEMA)
        self._conn.commit()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._conn is not None:
            try:
                self._conn.commit()
            finally:
                self._conn.close()
                self._conn = None

    def lookup(self, path: str, st: os.stat_result) -> Optional[str]:
        assert self._conn is not None
        row = self._conn.execute(
            "SELECT size, mtime_ns, inode, algorithm, checksum FROM checksum_cache WHERE path = ?",
            (path,),
        ).fetchone()
        if not row:
            return None
        size, mtime_ns, inode, algorithm, checksum = row
        if (size == st.st_size and mtime_ns == st.st_mtime_ns and inode == st.st_ino
                and algorithm == self.algorithm and checksum):
            return checksum
        return None

    def store(self, path: str, st: os.stat_result, checksum: str) -> None:
        assert self._conn is not None
        self._conn.execute(
            "INSERT OR REPLACE INTO checksum_cache (path, size, mtime_ns, inode, algorithm, checksum, updated) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (path, int(st.st_size), int(st.st_mtime_ns), int(st.st_ino), self.algorithm, checksum, time.time()),
        )
        self._pending += 1
        if self._pending >= self.commit_every:
            self._conn.commit()
            self._pending = 0

    def get_or_compute(self, path: str, st: os.stat_result, compute: Callable[[str], str]) -> Tuple[str, bool]:
        """Return (checksum, cache_hit)."""
        cached = self.lookup(path, st)
        if cached:
            self.hits += 1
            return cached, True
        checksum = compute(path)
        # Only cache if the file did not change while it was being hashed.
        try:
            st_after = os.stat(path)
            unchanged = (st_after.st_size == st.st_size and st_after.st_mtime_ns == st.st_mtime_ns
                         and st_after.st_ino == st.st_ino)
        except OSError:
            unchanged = False
        if unchanged:
            self.store(path, st, checksum)
        self.misses += 1
        self.hashed_bytes += int(st.st_size)
        return checksum, False

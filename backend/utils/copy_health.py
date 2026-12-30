"""Which files still have a copy on tape, according to the catalog.

A copy exists for every ``archived_files`` row. Deleting a tape from the library
(DELETE /api/tapes/<barcode>) removes its rows, so the files that were only on
that tape no longer have a copy and are queued again by the next backup of
their source.
"""

import sqlite3
from typing import Dict, List, Set, Tuple


def _rows(conn: sqlite3.Connection, sql: str, params: Tuple = ()) -> List[Tuple]:
    try:
        return list(conn.execute(sql, params))
    except sqlite3.OperationalError:
        return []


def unusable_tapes(conn: sqlite3.Connection) -> Set[str]:
    """Kept for callers; tapes are no longer flagged individually."""
    return set()


def usable_checksum_catalog(conn: sqlite3.Connection) -> Dict[str, List[str]]:
    """checksum -> tapes holding a catalogued copy."""
    catalog: Dict[str, List[str]] = {}
    for checksum, barcode in _rows(
        conn,
        "SELECT checksum, tape_barcode FROM archived_files WHERE checksum IS NOT NULL AND checksum != ''",
    ):
        catalog.setdefault(checksum, []).append(barcode)
    return catalog


def usable_paths(conn: sqlite3.Connection, source_root: str) -> Dict[str, Set[int]]:
    """relative path -> sizes of catalogued copies for files of ``source_root``."""
    root = source_root.rstrip("/")
    out: Dict[str, Set[int]] = {}
    for file_path, size in _rows(
        conn,
        "SELECT file_path, file_size FROM archived_files WHERE file_path LIKE ?",
        (root + "/%",),
    ):
        out.setdefault(file_path[len(root) + 1:], set()).add(int(size or 0))
    return out

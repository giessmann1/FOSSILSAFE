"""Which files still have a copy on tape, according to the catalog.

A copy exists for every ``archived_files`` row. Deleting a tape from the library
(DELETE /api/tapes/<barcode>) removes its rows, so the files that were only on
that tape no longer have a copy and are queued again by the next backup of
their source.
"""

import sqlite3
from typing import Dict, List, Set, Tuple

from backend.utils import file_parts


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
    # A file stored in parts has a copy if every part is still catalogued.
    for _path, _size, checksum, tapes in file_parts.complete_split_copies(conn):
        if checksum:
            catalog.setdefault(checksum, []).extend(tapes)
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
    for file_path, size, _checksum, _tapes in file_parts.complete_split_copies(conn):
        if file_path.startswith(root + "/"):
            out.setdefault(file_path[len(root) + 1:], set()).add(int(size))
    return out

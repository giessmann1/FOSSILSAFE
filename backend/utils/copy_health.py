"""Which tape copies can still be relied on.

A tape's ``trust_status`` decides whether its copies count when planning
backups:

* ``lost`` (set manually) and ``untrusted`` (most files unreadable): no copy on
  the tape counts; every file on it is backed up again.
* ``partial``: only the files listed in ``damaged_copies`` are written again.

``damaged_copies`` is filled by verification for files that could be read but
were wrong (checksum mismatch), unreadable or missing from the tape.
"""

import sqlite3
from typing import Dict, Iterable, List, Set, Tuple

UNUSABLE_TRUST = ("lost", "untrusted")
UNUSABLE_STATUS = ("error", "offline", "lost")
DAMAGE_REASONS = ("checksum_mismatch", "read_or_decode_error", "missing_from_tape")
# Above this share of damaged files a tape is marked untrusted instead of partial.
UNTRUSTED_FRACTION = 0.5

_SCHEMA = """
CREATE TABLE IF NOT EXISTS damaged_copies (
    tape_barcode TEXT NOT NULL,
    file_path_on_tape TEXT NOT NULL,
    reason TEXT,
    detected_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (tape_barcode, file_path_on_tape)
)
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(_SCHEMA)


def _rows(conn: sqlite3.Connection, sql: str, params: Tuple = ()) -> List[Tuple]:
    try:
        return list(conn.execute(sql, params))
    except sqlite3.OperationalError:
        return []


def unusable_tapes(conn: sqlite3.Connection) -> Set[str]:
    rows = _rows(conn, "SELECT barcode, status, trust_status FROM tapes")
    out = set()
    for barcode, status, trust in rows:
        if (trust or "").lower() in UNUSABLE_TRUST or (status or "").lower() in UNUSABLE_STATUS:
            out.add(barcode)
    return out


def damaged_keys(conn: sqlite3.Connection) -> Set[Tuple[str, str]]:
    return {(b, p) for b, p in _rows(conn, "SELECT tape_barcode, file_path_on_tape FROM damaged_copies")}


def usable_checksum_catalog(conn: sqlite3.Connection) -> Dict[str, List[str]]:
    """checksum -> tapes holding a usable copy."""
    bad_tapes = unusable_tapes(conn)
    damaged = damaged_keys(conn)
    catalog: Dict[str, List[str]] = {}
    for checksum, barcode, path_on_tape in _rows(
        conn,
        "SELECT checksum, tape_barcode, file_path_on_tape FROM archived_files "
        "WHERE checksum IS NOT NULL AND checksum != ''",
    ):
        if barcode in bad_tapes or (barcode, path_on_tape) in damaged:
            continue
        catalog.setdefault(checksum, []).append(barcode)
    return catalog


def usable_paths(conn: sqlite3.Connection, source_root: str) -> Dict[str, Set[int]]:
    """relative path -> sizes of usable copies for files of ``source_root``."""
    root = source_root.rstrip("/")
    bad_tapes = unusable_tapes(conn)
    damaged = damaged_keys(conn)
    out: Dict[str, Set[int]] = {}
    for file_path, size, barcode, path_on_tape in _rows(
        conn,
        "SELECT file_path, file_size, tape_barcode, file_path_on_tape FROM archived_files "
        "WHERE file_path LIKE ?",
        (root + "/%",),
    ):
        if barcode in bad_tapes or (barcode, path_on_tape) in damaged:
            continue
        rel = file_path[len(root) + 1:]
        out.setdefault(rel, set()).add(int(size or 0))
    return out


def record_verification(conn: sqlite3.Connection, barcode: str, files_checked: int,
                        failure_details: Iterable[Dict]) -> str:
    """Store damaged copies from a verification and return the new trust status.

    Tape-level operation errors (not inserted, mount failures) are not evidence
    that data is gone, so they never change the trust status.
    """
    ensure_schema(conn)
    damaged = [d for d in failure_details if d.get("reason") in DAMAGE_REASONS and d.get("file")]
    conn.execute("DELETE FROM damaged_copies WHERE tape_barcode = ?", (barcode,)) if files_checked else None
    for item in damaged:
        conn.execute(
            "INSERT OR REPLACE INTO damaged_copies (tape_barcode, file_path_on_tape, reason) VALUES (?, ?, ?)",
            (barcode, item["file"], item.get("reason")),
        )
    if not files_checked and not damaged:
        conn.commit()
        return ""
    total = max(int(files_checked or 0), len(damaged), 1)
    if not damaged:
        trust = "trusted"
    elif len(damaged) / total > UNTRUSTED_FRACTION:
        trust = "untrusted"
    else:
        trust = "partial"
    conn.execute("UPDATE tapes SET trust_status = ? WHERE barcode = ?", (trust, barcode))
    conn.commit()
    return trust

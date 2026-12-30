"""Naming scheme for new tapes: <prefix><number, zero-padded><suffix>, e.g. FS0001L5.

Stored as JSON in the ``settings`` table under ``tape_naming``. The scheme only
decides which names are *suggested* for new tapes; existing tapes keep their
names. A name counts as taken if a tape with that name is registered, if an
unfinished job lists it, or if a tape with that name was deleted from the
library (its label still exists).
"""

import json
import re
import sqlite3
from typing import Dict, List, Optional

SETTING_KEY = "tape_naming"
DEFAULTS: Dict = {"prefix": "FS", "digits": 4, "start": 1, "suffix": "L5", "generation": "L5"}
GENERATIONS = ("L5", "L6", "L7", "L8", "L9")
ACTIVE_JOB_STATUSES = ("pending", "queued", "running", "paused", "waiting_for_drive",
                       "queued_waiting_media", "initializing", "verifying")
_TEXT_RE = re.compile(r"^[A-Z0-9_-]*$")


def validate(cfg: Dict) -> Dict:
    """Return a cleaned copy of ``cfg`` or raise ValueError."""
    out = dict(DEFAULTS)
    out.update({k: v for k, v in (cfg or {}).items() if k in DEFAULTS})
    out["prefix"] = str(out["prefix"] or "").strip().upper()
    out["suffix"] = str(out["suffix"] or "").strip().upper()
    out["generation"] = str(out["generation"] or "L5").strip().upper()
    try:
        out["digits"] = int(out["digits"])
        out["start"] = int(out["start"])
    except (TypeError, ValueError):
        raise ValueError("digits and start must be whole numbers")
    if not _TEXT_RE.match(out["prefix"]) or not _TEXT_RE.match(out["suffix"]):
        raise ValueError("prefix and suffix may only contain A-Z, 0-9, '-' and '_'")
    if not 1 <= out["digits"] <= 8:
        raise ValueError("digits must be between 1 and 8")
    if out["start"] < 0 or out["start"] >= 10 ** out["digits"]:
        raise ValueError(f"start must be between 0 and {10 ** out['digits'] - 1}")
    if out["generation"] not in GENERATIONS:
        raise ValueError(f"generation must be one of {', '.join(GENERATIONS)}")
    if len(out["prefix"]) + out["digits"] + len(out["suffix"]) > 32:
        raise ValueError("tape names may be at most 32 characters long")
    return out


def load(conn: sqlite3.Connection) -> Dict:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING_KEY,)).fetchone()
    except sqlite3.Error:
        row = None
    if not row:
        return dict(DEFAULTS)
    try:
        return validate(json.loads(row[0]))
    except (ValueError, TypeError):
        return dict(DEFAULTS)


def save(conn: sqlite3.Connection, cfg: Dict) -> Dict:
    clean = validate(cfg)
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (SETTING_KEY, json.dumps(clean)))
    conn.commit()
    return clean


def format_name(cfg: Dict, number: int) -> str:
    return f"{cfg['prefix']}{number:0{cfg['digits']}d}{cfg['suffix']}"


def taken_names(conn: sqlite3.Connection) -> set:
    taken = set()

    def add_rows(sql: str, params=()):
        try:
            return list(conn.execute(sql, params))
        except sqlite3.Error:
            return []

    for row in add_rows("SELECT barcode FROM tapes"):
        taken.add(str(row[0] or "").upper())
    marks = ",".join("?" * len(ACTIVE_JOB_STATUSES))
    for row in add_rows(f"SELECT tapes FROM jobs WHERE status IN ({marks})", ACTIVE_JOB_STATUSES):
        try:
            taken.update(str(t).upper() for t in json.loads(row[0] or "[]"))
        except (TypeError, ValueError):
            pass
    for row in add_rows("SELECT key FROM settings WHERE key LIKE 'retired_tape.%'"):
        taken.add(str(row[0])[len("retired_tape."):].upper())
    return taken


def next_free_names(conn: sqlite3.Connection, count: int, cfg: Optional[Dict] = None) -> List[str]:
    cfg = cfg or load(conn)
    taken = taken_names(conn)
    names: List[str] = []
    n = int(cfg["start"])
    limit = 10 ** int(cfg["digits"])
    while len(names) < count and n < limit:
        name = format_name(cfg, n)
        if name not in taken:
            names.append(name)
        n += 1
    if len(names) < count:
        raise ValueError("No free tape names left in this naming scheme; increase digits or change prefix")
    return names


def unused_registered_tapes(conn: sqlite3.Connection) -> List[str]:
    """Registered tapes that hold no catalogued files and are not claimed by an
    unfinished job: blank spares that should be used before new names."""
    try:
        rows = list(conn.execute(
            # The catalog is the truth: a freshly formatted tape reports a little
            # LTFS overhead as used bytes and may be marked 'used' by a stats
            # refresh, yet holds no backed-up files.
            "SELECT t.barcode FROM tapes t "
            "WHERE LOWER(COALESCE(t.status, 'available')) NOT IN "
            "('error', 'damaged', 'retired', 'offline', 'cleaning', 'expired', 'recovery_needed', 'full') "
            "AND NOT EXISTS (SELECT 1 FROM archived_files a WHERE a.tape_barcode = t.barcode) "
            "ORDER BY t.barcode"
        ))
    except sqlite3.Error:
        return []
    claimed = set()
    marks = ",".join("?" * len(ACTIVE_JOB_STATUSES))
    try:
        for row in conn.execute(f"SELECT tapes FROM jobs WHERE status IN ({marks})", ACTIVE_JOB_STATUSES):
            try:
                claimed.update(str(t).upper() for t in json.loads(row[0] or "[]"))
            except (TypeError, ValueError):
                pass
    except sqlite3.Error:
        pass
    out = []
    for (barcode,) in rows:
        b = str(barcode or "")
        if b and b.upper() not in claimed and not b.upper().startswith("CLN"):
            out.append(b)
    return out


def allocate(conn: sqlite3.Connection, count: int, cfg: Optional[Dict] = None) -> List[str]:
    """Names for ``count`` new tapes: unused registered spares first, then new names."""
    spares = unused_registered_tapes(conn)[:count]
    return spares + (next_free_names(conn, count - len(spares), cfg) if count > len(spares) else [])


STOCK_KEY = "blank_tapes_in_stock"


def get_stock(conn: sqlite3.Connection) -> int:
    """Blank tapes on the shelf that are not registered yet (entered by the operator)."""
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (STOCK_KEY,)).fetchone()
        return max(0, int(json.loads(row[0]))) if row else 0
    except (sqlite3.Error, TypeError, ValueError):
        return 0


def set_stock(conn: sqlite3.Connection, count) -> int:
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise ValueError("blank_tapes_in_stock must be a whole number")
    if count < 0 or count > 100000:
        raise ValueError("blank_tapes_in_stock must be between 0 and 100000")
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (STOCK_KEY, json.dumps(count)))
    conn.commit()
    return count


def take_from_stock(conn: sqlite3.Connection) -> int:
    """A new tape was registered: one blank tape less on the shelf (never below 0)."""
    current = get_stock(conn)
    if current > 0:
        return set_stock(conn, current - 1)
    return 0

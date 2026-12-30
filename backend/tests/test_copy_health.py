import sqlite3

from backend.backup_engine import compute_incremental_plan
from backend.tools.plan import fast_plan, next_free_names
from backend.utils import copy_health


def _db():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript(
        "create table tapes(barcode text);"
        "create table settings(key text primary key, value text);"
        "create table jobs(status text, tapes text);"
        "create table archived_files(checksum text, tape_barcode text, file_path text, "
        "file_size int, file_path_on_tape text);"
        "insert into tapes values ('FS0001L5');"
        "insert into archived_files values ('h1','FS0001L5','/src/a',10,'a');"
        "insert into archived_files values ('h2','FS0001L5','/src/b',20,'b');"
    )
    return c


FILES = [{"path": "a", "size": 10, "checksum": "h1", "mtime": 1.0},
         {"path": "b", "size": 20, "checksum": "h2", "mtime": 1.0}]
SNAP = {"a": "h1", "b": "h2"}
MANIFEST = {"files": [dict(f) for f in FILES]}


def _exact(conn):
    cat = copy_health.usable_checksum_catalog(conn)
    avail = [r[0] for r in conn.execute("select barcode from tapes")]
    plan = compute_incremental_plan(FILES, SNAP, cat, avail, require_usable_copy=True)
    return sorted(e["path"] for e in plan["to_backup"])


def _fast(conn):
    plan = fast_plan(FILES, MANIFEST, copy_health.usable_paths(conn, "/src"))
    return sorted(e["path"] for e in plan["to_backup"])


def _delete_tape(conn, barcode):
    # same statements as DELETE /api/tapes/<barcode>
    conn.execute("DELETE FROM archived_files WHERE tape_barcode = ?", (barcode,))
    conn.execute("DELETE FROM tapes WHERE barcode = ?", (barcode,))
    conn.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (f"retired_tape.{barcode}", "x"))


def test_files_on_existing_tape_are_skipped():
    c = _db()
    assert _exact(c) == [] and _fast(c) == []


def test_deleting_tape_requeues_its_files():
    c = _db()
    _delete_tape(c, "FS0001L5")
    assert _exact(c) == ["a", "b"] and _fast(c) == ["a", "b"]


def test_files_with_a_second_copy_stay_skipped():
    c = _db()
    c.execute("insert into tapes values ('FS0002L5')")
    c.execute("insert into archived_files values ('h1','FS0002L5','/src/a',10,'a')")
    _delete_tape(c, "FS0001L5")
    assert _exact(c) == ["b"] and _fast(c) == ["b"]


def test_deleted_tape_name_is_never_suggested_again():
    c = _db()
    _delete_tape(c, "FS0001L5")
    assert next_free_names(c, "FS", "L5", 2) == ["FS0002L5", "FS0003L5"]

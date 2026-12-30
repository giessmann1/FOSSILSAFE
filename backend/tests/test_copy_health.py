import sqlite3

from backend.backup_engine import compute_incremental_plan
from backend.tools.plan import fast_plan
from backend.utils import copy_health


def _db():
    c = sqlite3.connect(":memory:")
    c.executescript(
        "create table tapes(barcode text, status text, trust_status text);"
        "create table archived_files(checksum text, tape_barcode text, file_path text, "
        "file_size int, file_path_on_tape text);"
        "insert into tapes values ('FS0001L5','available','trusted');"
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
    bad = copy_health.unusable_tapes(conn)
    avail = [r[0] for r in conn.execute("select barcode from tapes") if r[0] not in bad]
    plan = compute_incremental_plan(FILES, SNAP, cat, avail, require_usable_copy=True)
    return sorted(e["path"] for e in plan["to_backup"])


def _fast(conn):
    plan = fast_plan(FILES, MANIFEST, copy_health.usable_paths(conn, "/src"))
    return sorted(e["path"] for e in plan["to_backup"])


def test_healthy_tape_skips_unchanged_files():
    c = _db()
    assert _exact(c) == [] and _fast(c) == []


def test_lost_tape_rewrites_everything():
    c = _db()
    c.execute("update tapes set trust_status='lost'")
    assert _exact(c) == ["a", "b"] and _fast(c) == ["a", "b"]


def test_partial_tape_rewrites_only_damaged_files():
    c = _db()
    trust = copy_health.record_verification(c, "FS0001L5", 2, [
        {"file": "b", "reason": "checksum_mismatch"},
    ])
    assert trust == "partial"
    assert _exact(c) == ["b"] and _fast(c) == ["b"]


def test_tape_operation_error_does_not_change_trust():
    c = _db()
    trust = copy_health.record_verification(c, "FS0001L5", 0, [
        {"reason": "tape_operation_error", "error": "No usable cartridge in drive"},
    ])
    assert trust == ""
    assert c.execute("select trust_status from tapes").fetchone()[0] == "trusted"


def test_mostly_damaged_tape_becomes_untrusted():
    c = _db()
    trust = copy_health.record_verification(c, "FS0001L5", 2, [
        {"file": "a", "reason": "read_or_decode_error"},
        {"file": "b", "reason": "missing_from_tape"},
    ])
    assert trust == "untrusted"
    assert _exact(c) == ["a", "b"]

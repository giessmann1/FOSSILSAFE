import hashlib
import os
import sqlite3
from unittest.mock import MagicMock

from backend.backup_engine import BackupEngine
from backend.utils import copy_health, file_parts


def test_split_entries_creates_ordered_parts():
    entries = [{"path": "small", "size": 5, "checksum": "s"},
               {"path": "big.wt", "size": 25, "checksum": "W", "mtime": 1.0}]
    out = file_parts.split_entries(entries, 10)
    assert [e["path"] for e in out] == ["small", "big.wt.part001of003", "big.wt.part002of003", "big.wt.part003of003"]
    assert [(e["offset"], e["length"]) for e in out[1:]] == [(0, 10), (10, 10), (20, 5)]
    assert entries[1]["split_parts"] == [e["path"] for e in out[1:]]


def test_copy_range_reassemble_and_join(tmp_path):
    data = os.urandom(25_000)
    src = tmp_path / "big.wt"
    src.write_bytes(data)
    tape = tmp_path / "tape"
    parts = file_parts.split_entries([{"path": "big.wt", "size": len(data)}], 10_000)
    written = []
    for p in parts:
        dest = tape / p["path"]
        h = file_parts.copy_range(str(src), str(dest), p["offset"], p["length"])
        assert h == hashlib.sha256(data[p["offset"]:p["offset"] + p["length"]]).hexdigest()
        written.append(str(dest))
    groups = file_parts.reassemble(written)
    assert list(groups) == [str(tape / "big.wt")]
    out = file_parts.join_parts(groups[str(tape / "big.wt")], str(tmp_path / "restored.wt"))
    assert out == hashlib.sha256(data).hexdigest()
    assert (tmp_path / "restored.wt").read_bytes() == data


def test_incomplete_part_set_is_not_reassembled(tmp_path):
    paths = [str(tmp_path / "x.part001of003"), str(tmp_path / "x.part003of003")]
    assert file_parts.reassemble(paths) == {}


def test_engine_confirms_split_file_only_when_all_parts_written():
    eng = BackupEngine.__new__(BackupEngine)
    entry = {"path": "big.wt", "size": 25, "checksum": "W"}
    file_parts.split_entries([entry], 10)
    plan = {"to_backup": [entry], "skipped": []}
    assert eng._filter_confirmed_snapshot_files(plan, {"big.wt.part001of003"}) == []
    done = set(entry["split_parts"])
    confirmed = eng._filter_confirmed_snapshot_files(plan, done)
    assert [c["path"] for c in confirmed] == ["big.wt"]
    assert "split_parts" not in confirmed[0]


def test_complete_split_counts_as_a_copy_for_incremental_planning():
    c = sqlite3.connect(":memory:")
    c.executescript(
        "create table archived_files(job_id int, checksum text, tape_barcode text, file_path text, "
        "file_size int, file_path_on_tape text);"
        "insert into archived_files values (7,'p1','FS0002L5','/src/big.wt.part001of002',10,'big.wt.part001of002');"
        "insert into archived_files values (7,'p2','FS0003L5','/src/big.wt.part002of002',5,'big.wt.part002of002');"
    )
    file_parts.record_split(c, 7, "set", "/src/big.wt", 15, "WHOLE", 2, 10)
    assert copy_health.usable_checksum_catalog(c)["WHOLE"] == ["FS0002L5", "FS0003L5"]
    assert copy_health.usable_paths(c, "/src")["big.wt"] == {15}
    c.execute("delete from archived_files where tape_barcode='FS0003L5'")  # one tape deleted
    assert "WHOLE" not in copy_health.usable_checksum_catalog(c)
    assert "big.wt" not in copy_health.usable_paths(c, "/src")


def test_split_oversized_refuses_non_local_sources():
    eng = BackupEngine.__new__(BackupEngine)
    eng.db = MagicMock()
    entries = [{"path": "big", "size": 3_000_000_000_000}]
    assert eng._split_oversized(1, entries, ["FS0002L5"], "smb", "none") == entries
    out = eng._split_oversized(1, [dict(entries[0])], ["FS0002L5"], "local", "none")
    assert len(out) == 3 and all(p["size"] <= 1_275_000_000_000 for p in out)


def test_backup_file_part_streams_range_to_tape(tmp_path):
    data = os.urandom(30_000)
    src_root = tmp_path / "src"
    src_root.mkdir()
    (src_root / "big.wt").write_bytes(data)
    tape = tmp_path / "tape"
    tape.mkdir()
    eng = BackupEngine.__new__(BackupEngine)
    eng._get_tape_position = lambda p: None
    import backend.backup_engine as be
    old = be.MIN_FREE_SPACE_BUFFER
    be.MIN_FREE_SPACE_BUFFER = 0
    try:
        part = file_parts.split_entries([{"path": "big.wt", "size": len(data)}], 20_000)[1]
        ok, checksum, _pos = eng._backup_file_part(part, str(src_root), str(tape), True, "local")
    finally:
        be.MIN_FREE_SPACE_BUFFER = old
    assert ok
    assert (tape / "big.wt.part002of002").read_bytes() == data[20_000:]
    assert checksum == hashlib.sha256(data[20_000:]).hexdigest()

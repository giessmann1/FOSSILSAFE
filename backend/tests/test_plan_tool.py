from backend.tools.plan import fast_plan, pack_tapes


def test_pack_moves_file_to_next_tape_when_it_does_not_fit():
    out = pack_tapes([60, 50, 30], None, 100)
    assert out["tape_bytes"] == [60, 80]


def test_pack_uses_remaining_space_of_start_tape():
    out = pack_tapes([30, 30], 40, 100)
    assert out["tape_bytes"] == [30, 30]


def test_pack_counts_files_larger_than_a_tape():
    out = pack_tapes([150, 10], None, 100)
    assert out == {"tape_bytes": [10], "too_large": 1}


def test_fast_plan_detects_new_changed_and_unchanged():
    manifest = {"files": [
        {"path": "a", "size": 1, "mtime": 10.0},
        {"path": "b", "size": 2, "mtime": 10.0},
        {"path": "c", "size": 3},  # old manifest without mtime
    ]}
    files = [
        {"path": "a", "size": 1, "mtime": 10.0},
        {"path": "b", "size": 2, "mtime": 99.0},
        {"path": "c", "size": 3, "mtime": 5.0},
        {"path": "d", "size": 4, "mtime": 1.0},
    ]
    plan = fast_plan(files, manifest)
    assert sorted(e["path"] for e in plan["skipped"]) == ["a", "c"]
    assert {e["path"]: e["reason"] for e in plan["to_backup"]} == {"b": "CHANGED", "d": "NEW"}


def test_next_free_names_skips_registered_and_claimed_tapes():
    import sqlite3
    from backend.tools.plan import next_free_names
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        "create table tapes(barcode text); insert into tapes values ('FS0001L5');"
        "create table jobs(status text, tapes text);"
        "insert into jobs values ('queued_waiting_media', '[\"FS0001L5\", \"FS0002L5\"]');"
        "insert into jobs values ('completed', '[\"FS0003L5\"]');"
    )
    assert next_free_names(conn, "FS", "L5", 2) == ["FS0003L5", "FS0004L5"]


def test_plan_ignores_snapshot_when_all_tapes_were_deleted(tmp_path, monkeypatch):
    import json, os, sqlite3
    from backend.tools import plan as plan_tool
    from backend.backup_engine import compute_backup_set_id

    src = tmp_path / "Books"
    src.mkdir()
    (src / "a.epub").write_bytes(b"x" * 10)
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(plan_tool, "get_data_dir", lambda: str(data))
    manifest = data / "m.json"
    st = os.stat(src / "a.epub")
    manifest.write_text(json.dumps({"job_id": 1, "files": [
        {"path": "a.epub", "size": 10, "mtime": st.st_mtime, "checksum": "abc"}]}))
    c = sqlite3.connect(data / "lto_backup.db")
    c.executescript(
        "create table backup_snapshots(id integer primary key, backup_set_id text, manifest_path text, created_at text);"
        "create table archived_files(file_path text, file_size integer, checksum text, tape_barcode text);"
        "create table tapes(barcode text, status text, used_bytes integer);"
        "create table settings(key text primary key, value text);"
        "create table jobs(status text, tapes text);"
    )
    c.execute("insert into backup_snapshots values (1, ?, ?, '2026-01-01')",
              (compute_backup_set_id([str(src)]), str(manifest)))
    c.commit()
    c.close()

    result = plan_tool.run_plan(str(src), mode="incremental")
    assert result["files_missing_on_tape"] == 0
    assert "no copies" in result["basis"]

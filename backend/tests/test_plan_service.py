import json
import os
import sqlite3
import time

import pytest

from backend.services.plan_service import PlanService


class _DB:
    def __init__(self, path):
        self.path = path
        self.settings = {}
        self.sources = {"movies": {"id": "movies", "source_type": "local", "source_path": None}}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value

    def get_source(self, sid):
        return self.sources.get(sid)

    def get_tape(self, barcode):
        return None

    def _get_conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        return c


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FOSSILSAFE_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "lto_backup.db"
    c = sqlite3.connect(db_path)
    c.executescript(
        "create table tapes(barcode text, capacity_bytes int, used_bytes int, status text);"
        "create table backup_snapshots(id int, backup_set_id text, created_at text, manifest_path text);"
        "create table archived_files(checksum text, tape_barcode text);"
        "create table jobs(id int, source_id text, job_type text, status text, tapes text);"
    )
    c.commit()
    src = tmp_path / "Movies"
    src.mkdir()
    (src / "a.mkv").write_bytes(b"x" * 2000)
    db = _DB(str(db_path))
    db.sources["movies"]["source_path"] = str(src)
    return PlanService(db), db


def test_default_mode_and_update(env):
    svc, db = env
    assert svc.get_backup_mode("movies") == "incremental"
    svc.set_backup_mode("movies", "full")
    assert svc.get_backup_mode("movies") == "full"
    with pytest.raises(ValueError):
        svc.set_backup_mode("movies", "weekly")


def test_background_plan_completes_and_persists(env):
    svc, _db = env
    started = svc.start_plan("movies")
    assert started["status"] == "running"
    for _ in range(100):
        plan = svc.get_plan("movies")
        if plan and plan["status"] != "running":
            break
        time.sleep(0.05)
    assert plan["status"] == "completed"
    assert plan["files_to_write"] == 1
    assert plan["tapes_needed"] == 1
    assert plan["tape_names"] == ["FS0001L5"]
    # persisted for later requests / restarts
    svc2 = PlanService(_db)
    assert svc2.get_plan("movies")["status"] == "completed"


def test_rejects_unknown_and_non_local_sources(env):
    svc, db = env
    with pytest.raises(LookupError):
        svc.start_plan("nope")
    db.sources["share"] = {"id": "share", "source_type": "smb", "source_path": "//x/y"}
    with pytest.raises(ValueError):
        svc.start_plan("share")

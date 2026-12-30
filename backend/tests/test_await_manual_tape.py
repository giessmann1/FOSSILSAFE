import threading
import time
from unittest.mock import MagicMock

from backend.backup_engine import BackupEngine


class _Ctl:
    def __init__(self, barcode=None):
        self.manual_tape_barcode = barcode

    def is_drive_only(self):
        return True


def _engine():
    eng = BackupEngine.__new__(BackupEngine)
    eng.db = MagicMock()
    eng.webhook_service = None
    eng.cancel_flags = {1: threading.Event()}
    eng._emit_job_update = MagicMock()
    return eng


def test_returns_immediately_when_tape_registered():
    eng = _engine()
    assert eng._await_manual_tape(1, _Ctl("FS0002L5"), "FS0002L5", 0, 2, 3) is True
    eng.db.update_job_status.assert_not_called()


def test_waits_until_tape_registered(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    eng = _engine()
    ctl = _Ctl(None)
    calls = {"n": 0}

    def fake_sleep(_):
        calls["n"] += 1
        if calls["n"] == 3:
            ctl.manual_tape_barcode = "FS0002L5"

    monkeypatch.setattr(time, "sleep", fake_sleep)
    assert eng._await_manual_tape(1, ctl, "FS0002L5", 0, 2, 3) is True
    statuses = [c.args[1] for c in eng.db.update_job_status.call_args_list]
    assert statuses == ["queued_waiting_media", "running"]


def test_cancel_stops_waiting(monkeypatch):
    eng = _engine()
    monkeypatch.setattr(time, "sleep", lambda s: eng.cancel_flags[1].set())
    assert eng._await_manual_tape(1, _Ctl(None), "FS0002L5", 0, 2, 3) is False


def test_auto_format_only_when_enabled_and_tape_is_new(monkeypatch):
    import sqlite3
    eng = _engine()
    conn = sqlite3.connect(":memory:")
    conn.execute("create table archived_files(tape_barcode text)")
    eng.db._get_conn = lambda: conn
    eng.db.get_tape = lambda b: {"ltfs_formatted": 0, "used_bytes": 0}
    monkeypatch.delenv("FOSSILSAFE_AUTO_FORMAT_NEW_TAPES", raising=False)
    assert eng._should_auto_format("FS0002L5") is False
    monkeypatch.setenv("FOSSILSAFE_AUTO_FORMAT_NEW_TAPES", "1")
    assert eng._should_auto_format("FS0002L5") is True
    eng.db.get_tape = lambda b: {"ltfs_formatted": 1, "used_bytes": 0}
    assert eng._should_auto_format("FS0001L5") is False
    eng.db.get_tape = lambda b: None
    conn.execute("insert into archived_files values ('FS0003L5')")
    assert eng._should_auto_format("FS0003L5") is False


class _AdoptCtl(_Ctl):
    def __init__(self, state, known_serial=None):
        super().__init__(None)
        self.state = state
        self.known_serial = known_serial

    def detect_inserted_tape(self, drive=0, ignore_reservation=False):
        return {"state": self.state, "serial": "S1"}

    def _serial_for_name(self, name):
        return self.known_serial

    def ensure_medium_loaded(self, drive=0):
        return True

    def set_manual_tape(self, barcode):
        self.manual_tape_barcode = barcode


def _engine_with_catalog(rows=()):
    import sqlite3
    eng = _engine()
    conn = sqlite3.connect(":memory:")
    conn.execute("create table archived_files(tape_barcode text)")
    for r in rows:
        conn.execute("insert into archived_files values (?)", (r,))
    eng.db._get_conn = lambda: conn
    eng.db.get_tape = lambda b: None
    return eng


def test_unassigned_tape_is_adopted_for_a_new_tape():
    eng = _engine_with_catalog()
    ctl = _AdoptCtl("unassigned")
    assert eng._await_manual_tape(1, ctl, "FS0002L5", 0, 1, 1) is True
    assert ctl.manual_tape_barcode == "FS0002L5"
    eng.db.add_tape.assert_called_once()


def test_unassigned_tape_is_not_used_for_a_tape_that_holds_data(monkeypatch):
    eng = _engine_with_catalog(rows=["FS0001L5"])
    monkeypatch.setattr(time, "sleep", lambda s: eng.cancel_flags[1].set())
    ctl = _AdoptCtl("unassigned")
    assert eng._await_manual_tape(1, ctl, "FS0001L5", 0, 1, 2) is False
    assert ctl.manual_tape_barcode is None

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

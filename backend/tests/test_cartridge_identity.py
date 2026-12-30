from types import SimpleNamespace

import pytest

from backend.tape_controller import TapeLibraryController as TapeController


class _DB:
    def __init__(self):
        self.settings = {}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value

    def get_settings(self):
        return dict(self.settings)


class _Runner:
    def __init__(self, serial):
        self.serial = serial

    def run(self, cmd, **kw):
        if self.serial is None:
            return SimpleNamespace(returncode=1, stdout="", stderr="not ready")
        return SimpleNamespace(returncode=0, stdout=f"Medium serial number: {self.serial}\n", stderr="")


def _ctl(serial):
    c = TapeController.__new__(TapeController)
    c.db = _DB()
    c.command_runner = _Runner(serial)
    c.drive_only_mode = True
    c.manual_tape_barcode = None
    c.mounted_tape = None
    c.mounted_tapes = {}
    c.drive_sg = "/dev/sg7"
    c.device = "/dev/nst0"
    c.drive_devices = {}
    c._log_event = lambda *a, **k: None
    return c


def test_first_registration_binds_serial_and_restart_recognises_it():
    c = _ctl("AD5DR4PNR5")
    c.set_manual_tape("FS0001L5")
    assert c.db.settings["cartridge_serial.FS0001L5"] == "AD5DR4PNR5"
    c.manual_tape_barcode = None
    c.mounted_tape = None
    assert c.identify_inserted_tape(0) == "FS0001L5"


def test_rejects_registering_known_cartridge_under_other_name():
    c = _ctl("AD5DR4PNR5")
    c.set_manual_tape("FS0001L5")
    with pytest.raises(ValueError):
        c.set_manual_tape("FS0002L5")


def test_rejects_name_on_different_cartridge():
    c = _ctl("AD5DR4PNR5")
    c.set_manual_tape("FS0001L5")
    c.command_runner = _Runner("OTHER123")
    with pytest.raises(ValueError):
        c.set_manual_tape("FS0001L5")


def test_unknown_or_unreadable_cartridge_is_not_identified():
    c = _ctl(None)
    assert c.identify_inserted_tape(0) is None
    c.set_manual_tape("FS0003L5")  # still allowed without MAM
    assert c.manual_tape_barcode == "FS0003L5"


def _detect_ctl(serial, loaded=True):
    c = _ctl(serial)
    c._medium_present = lambda drive=0: loaded
    c._is_ltfs_mounted = lambda drive=0, mount_point=None: False
    return c


def test_detect_reports_empty_unassigned_and_registered():
    assert _detect_ctl(None, loaded=False).detect_inserted_tape()["state"] == "not_loaded"
    c = _detect_ctl("NEWSERIAL1")
    det = c.detect_inserted_tape()
    assert det["state"] == "unassigned" and det["serial"] == "NEWSERIAL1"
    c.set_manual_tape("FS0002L5")
    c.manual_tape_barcode = None
    det = c.detect_inserted_tape()
    assert det == {"state": "registered", "name": "FS0002L5", "serial": "NEWSERIAL1", "loaded": True}


def test_detection_is_cached_and_cleared_on_registration():
    c = _detect_ctl("NEWSERIAL2")
    calls = {"n": 0}
    real = c.get_cartridge_serial

    def counting(drive=0):
        calls["n"] += 1
        return real(drive)

    c.get_cartridge_serial = counting
    assert c.detect_inserted_tape(max_age=20)["state"] == "unassigned"
    assert c.detect_inserted_tape(max_age=20)["state"] == "unassigned"
    assert calls["n"] == 1                       # second answer came from the cache
    c.set_manual_tape("FS0005L5")                # registration clears the cache
    assert c.detect_inserted_tape(max_age=20)["state"] == "registered"
    assert c.detect_inserted_tape()["state"] == "registered"   # no max_age: always fresh



def test_unloaded_cartridge_is_loaded_and_recognised_when_asked():
    c = _detect_ctl("AD5DR4PNR5", loaded=False)
    c.set_manual_tape("TAPE-2")
    c.manual_tape_barcode = None
    c.mounted_tape = None
    state = {"loaded": False}
    c._medium_present = lambda drive=0: state["loaded"]

    def load(drive=0):
        state["loaded"] = True
        return True

    c.ensure_medium_loaded = load
    assert c.detect_inserted_tape()["state"] == "not_loaded"        # UI: no automatic load
    det = c.detect_inserted_tape(try_load=True)                      # job / register: load it
    assert det["state"] == "registered" and det["name"] == "TAPE-2"


def test_tapes_are_never_ejected_unless_asked():
    c = _detect_ctl("AD5DR4PNR5")
    cmds = []
    c.command_runner = SimpleNamespace(run=lambda cmd, **kw: cmds.append(cmd) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    c._get_drive_release_block = lambda drive: None
    c._release_verified_at = {}
    c.unmount_ltfs = lambda drive=0: True
    c.mounted_tape = "TAPE-2"
    c.manual_tape_barcode = "TAPE-2"
    assert c.unload_tape(drive=0) is True                    # job cleanup: stays loaded
    assert not any("offline" in cmd for cmd in cmds)
    assert c.manual_tape_barcode == "TAPE-2"
    c.unload_tape(drive=0, eject=True)                        # operator pressed Eject
    assert any("offline" in cmd for cmd in cmds)


def test_no_automatic_reload_after_manual_eject():
    c = _detect_ctl(None, loaded=False)
    loads = []
    c.command_runner = SimpleNamespace(run=lambda cmd, **kw: loads.append(cmd) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    c._suppress_autoload = True
    assert c.ensure_medium_loaded(0) is False
    assert not any("load" in cmd for cmd in loads)


def test_hashed_ltfs_serial_matches_its_tape_name():
    from backend.tape_controller import TapeLibraryController as T
    serial = T._derive_tape_serial(None, "TAPE-01")
    assert serial == "GP2TGG"
    assert T._barcodes_match("TAPE-01", serial)
    assert not T._barcodes_match("TAPE-02", serial)
    assert T._barcodes_match("FS0001L5", "FS0001")


def test_eject_retries_while_drive_is_busy(monkeypatch):
    import time as _time
    monkeypatch.setattr(_time, "sleep", lambda s: None)
    c = _detect_ctl("AD5DR4PNR5")
    calls = {"offline": 0}

    def run(cmd, **kw):
        if "offline" in cmd:
            calls["offline"] += 1
            if calls["offline"] < 3:
                return SimpleNamespace(returncode=1, stdout="", stderr="/dev/nst0: Device or resource busy")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    c.command_runner = SimpleNamespace(run=run)
    c._get_drive_release_block = lambda drive: None
    c._release_verified_at = {}
    c.unmount_ltfs = lambda drive=0: True
    c.mounted_tape = "TAPE-01"
    c.manual_tape_barcode = "TAPE-01"
    c.unload_tape(drive=0, eject=True)
    assert calls["offline"] == 3


def test_busy_eject_after_ltfs_release_does_not_block_the_drive(monkeypatch):
    import time as _time
    monkeypatch.setattr(_time, "sleep", lambda s: None)
    c = _detect_ctl("AD5DR4PNR5")
    c.command_runner = SimpleNamespace(run=lambda cmd, **kw: SimpleNamespace(
        returncode=1 if "offline" in cmd else 0, stdout="", stderr="Device or resource busy"))
    c._eject_busy_timeout = 0
    c._get_drive_release_block = lambda drive: None
    c._release_verified_at = {}
    c.unmount_ltfs = lambda drive=0: True
    c._is_ltfs_mounted = lambda drive=0, mount_point=None: False
    latched = []
    c._latch_drive_release_block = lambda *a, **k: latched.append(a)
    c.mounted_tape = "TAPE-01"
    c.manual_tape_barcode = "TAPE-01"
    import pytest
    with pytest.raises(Exception, match="Try again"):
        c.unload_tape(drive=0, eject=True)
    assert latched == []

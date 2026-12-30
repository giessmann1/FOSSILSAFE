import sqlite3

import pytest

from backend.utils import tape_naming


def _db():
    c = sqlite3.connect(":memory:")
    c.executescript(
        "create table settings(key text primary key, value text);"
        "create table tapes(barcode text);"
        "create table jobs(status text, tapes text);"
        "insert into tapes values ('FS0001L5');"
    )
    return c


def test_default_scheme():
    c = _db()
    assert tape_naming.next_free_names(c, 2) == ["FS0002L5", "FS0003L5"]


def test_changed_scheme_keeps_old_names_and_starts_new_series():
    c = _db()
    tape_naming.save(c, {"prefix": "MOV", "digits": 3, "start": 1, "suffix": "L5", "generation": "L5"})
    assert tape_naming.next_free_names(c, 2) == ["MOV001L5", "MOV002L5"]
    # the existing FS tape is untouched
    assert [r[0] for r in c.execute("select barcode from tapes")] == ["FS0001L5"]


def test_start_number_and_taken_names_are_respected():
    c = _db()
    c.execute("insert into tapes values ('AB0101L6')")
    c.execute("insert into settings values ('retired_tape.AB0102L6', 'x')")
    tape_naming.save(c, {"prefix": "ab", "digits": 4, "start": 101, "suffix": "l6", "generation": "L6"})
    assert tape_naming.next_free_names(c, 1) == ["AB0103L6"]


@pytest.mark.parametrize("cfg", [
    {"prefix": "F S"}, {"digits": 0}, {"digits": 9}, {"start": 10000}, {"generation": "L4"},
])
def test_invalid_schemes_are_rejected(cfg):
    with pytest.raises(ValueError):
        tape_naming.validate(cfg)


def test_stock_counts_down_and_never_below_zero():
    c = _db()
    assert tape_naming.get_stock(c) == 0
    tape_naming.set_stock(c, 2)
    assert tape_naming.take_from_stock(c) == 1
    assert tape_naming.take_from_stock(c) == 0
    assert tape_naming.take_from_stock(c) == 0
    with pytest.raises(ValueError):
        tape_naming.set_stock(c, -1)

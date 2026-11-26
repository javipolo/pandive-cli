"""dive_tanks / is_blank_tank against an in-memory Tank table."""

import sqlite3

import pytest

from pandive.db import LogBook, is_blank_tank


@pytest.mark.parametrize("tank,blank", [
    ({"Tanksize": 0, "O2": 21, "He": 0, "PresS": 0, "PresE": 0}, True),
    ({"Tanksize": None, "O2": None, "He": None, "PresS": None, "PresE": None}, True),
    ({"Tanksize": 0, "O2": 32, "He": 0, "PresS": 0, "PresE": 0}, False),  # carries the mix
    ({"Tanksize": 0, "O2": 21, "He": 35, "PresS": 0, "PresE": 0}, False),
    ({"Tanksize": 12, "O2": 21, "He": 0, "PresS": 0, "PresE": 0}, False),
    ({"Tanksize": 0, "O2": 21, "He": 0, "PresS": 200, "PresE": 0}, False),
])
def test_is_blank_tank(tank, blank):
    assert is_blank_tank(tank) is blank


def test_dive_tanks_drops_only_redundant_blanks():
    db = LogBook.__new__(LogBook)
    db.conn = sqlite3.connect(":memory:")
    db.conn.row_factory = sqlite3.Row
    db._dive_tanks = None
    db.conn.execute("CREATE TABLE Tank (ID INTEGER PRIMARY KEY, LogID, SortOrd, "
                    "Tanksize, O2, He, PresS, PresE, Name)")
    rows = [
        (1, 1, 15, 32, 0, 200, 70),   # dive 1: a real tank ...
        (1, 2, 0, 21, 0, 0, 0),       # ... and a blank leftover -> dropped
        (2, 1, 0, 32, 0, 0, 0),       # dive 2: mix-only tank -> kept
        (3, 1, 0, 21, 0, 0, 0),       # dive 3: only blanks -> keep the first
        (3, 2, 0, 21, 0, 0, 0),
    ]
    db.conn.executemany("INSERT INTO Tank (LogID, SortOrd, Tanksize, O2, He, PresS, "
                        "PresE) VALUES (?,?,?,?,?,?,?)", rows)
    tanks = db.dive_tanks()
    assert [t["Tanksize"] for t in tanks[1]] == [15]
    assert [t["O2"] for t in tanks[2]] == [32]
    assert len(tanks[3]) == 1

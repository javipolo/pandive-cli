"""Tests for the `profile` command and its sampling helper."""

import json
import sqlite3

import pytest

from pandive import cli
from pandive.db import LogBook, sample_profile


def prof(interval, n, temps=True):
    return {"interval": interval,
            "times": [i * interval / 60.0 for i in range(n)],
            "depths": [float(i) for i in range(n)],
            "temps": [17.5] * n if temps else None}


def test_every_sample_by_default():
    assert len(sample_profile(prof(10, 31))) == 31


@pytest.mark.parametrize("interval", [1, 2, 4, 10, 20, 30])
def test_every_hits_exact_multiples(interval):
    rows = sample_profile(prof(interval, 1200 // interval + 1), 5)
    assert [r[0] for r in rows] == [0, 5, 10, 15, 20]


def test_every_uses_next_sample_without_drifting():
    # 45 s samples miss some 5-minute marks: take the next one, stay on the grid
    rows = sample_profile(prof(45, 22), 5)
    assert [r[0] for r in rows] == [0, 5.25, 10.5, 15]


def test_every_shorter_than_interval_keeps_all_samples():
    assert len(sample_profile(prof(60, 5), 0.5)) == 5


def test_dive_profile_skips_deleted_dives_sharing_the_number():
    db = LogBook.__new__(LogBook)
    db.conn = sqlite3.connect(":memory:")
    db.conn.row_factory = sqlite3.Row
    db.conn.execute("CREATE TABLE Logbook (ID, Number, DiverID, Status, ProfileInt, "
                    "Profile, Profile2)")
    db.conn.executemany("INSERT INTO Logbook VALUES (?,?,?,?,?,?,NULL)", [
        (1, 7, 4, 2, None, None),              # deleted, without a profile
        (2, 7, 4, 1, 10, "0123" + "0" * 8),    # the live dive
        (3, 8, 4, 2, 10, "0456" + "0" * 8),    # number only used by a deleted dive
    ])
    assert db.dive_profile(7, diver=4)["depths"] == [12.3]
    assert db.dive_profile(7, diver=4, include_deleted=True)["depths"] == [12.3]
    assert db.dive_profile(8, diver=4) is None
    assert db.dive_profile(8, diver=4, include_deleted=True)["depths"] == [45.6]


@pytest.fixture
def run(monkeypatch, capsys):
    """Run `profile 1 ...` against a stubbed logbook."""
    def _run(*args, profile=None, rows=({"Number": 1},), pre=()):
        db = LogBook.__new__(LogBook)
        monkeypatch.setattr(db, "dive_full", lambda *a, **k: list(rows), raising=False)
        monkeypatch.setattr(db, "dive_profile", lambda *a, **k: profile, raising=False)
        a = cli.build_parser().parse_args([*pre, "profile", "1", *args])
        a.func(db, a)
        return capsys.readouterr().out
    return _run


def test_csv(run):
    assert run("--every", "5", "--csv", profile=prof(60, 6)) == (
        "time_min,depth_m,temp_c\n0,0,17.5\n5,5,17.5\n")


def test_markdown_without_temperature(run):
    assert run("--every", "5", "--md", profile=prof(60, 6, temps=False)).splitlines() == [
        "| time_min | depth_m | temp_c |",
        "| -------: | ------: | -----: |",
        "|        0 |       0 |        |",
        "|        5 |       5 |        |",
    ]


def test_json(run):
    out = json.loads(run("--every", "5", profile=prof(60, 6), pre=["--json"]))
    assert out[1] == {"time_min": 5, "depth_m": 5, "temp_c": 17.5}


def test_missing_dive_or_profile_is_an_error(run):
    with pytest.raises(ValueError, match="no dive #1"):
        run(rows=())
    with pytest.raises(ValueError, match="no depth profile"):
        run()


@pytest.mark.parametrize("bad", ["0", "-5", "nan", "x"])
def test_every_must_be_positive(bad, capsys):
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["profile", "1", f"--every={bad}"])


def test_columns_pick_and_order(run):
    assert run("--every", "5", "--csv", "--columns", "depth, time_min",
               profile=prof(60, 6)) == "depth_m,time_min\n0,0\n5,5\n"


def test_add_columns_are_empty_and_last(run):
    args = ("--every", "5", "--columns", "time", "--add-column", "sitio, línea",
            "--add-column", "a|b")
    assert run(*args, "--csv", profile=prof(60, 6)) == (
        'time_min,"sitio, línea",a|b\n0,,\n5,,\n')
    assert run(*args, "--md", profile=prof(60, 6)).splitlines() == [
        "| time_min | sitio, línea | a\\|b |",
        "| -------: | ------------ | ---- |",
        "|        0 |              |      |",
        "|        5 |              |      |",
    ]
    assert json.loads(run(*args, profile=prof(60, 6), pre=["--json"]))[1] == {
        "time_min": 5, "sitio, línea": None, "a|b": None}


@pytest.mark.parametrize("args,msg", [
    (("--columns", "time,foo"), "unknown profile column 'foo'"),
    (("--columns", ""), "unknown profile column ''"),
    (("--columns", "time,time_min"), "duplicate column 'time_min'"),
    (("--add-column", "temp_c"), "duplicate column 'temp_c'"),
    (("--add-column", " "), "needs a name"),
])
def test_bad_columns(run, args, msg):
    with pytest.raises(ValueError, match=msg):
        run(*args, profile=prof(60, 6))

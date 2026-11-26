"""Tests for PANDIVE_* settings with the legacy DIVEMATE_* fallback."""

from __future__ import annotations

import pytest

from pandive import env
from pandive.gdrive import _candidates


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in ("PANDIVE_DB", "DIVEMATE_DB"):
        monkeypatch.delenv(var, raising=False)


def test_getenv_prefers_pandive(monkeypatch):
    monkeypatch.setenv("DIVEMATE_DB", "old.ddb")
    assert env.getenv("DB") == "old.ddb"
    monkeypatch.setenv("PANDIVE_DB", "new.ddb")
    assert env.getenv("DB") == "new.ddb"


def test_default_db_names(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert env.default_db() == "PanDive.ddb"
    (tmp_path / "DiveMate.ddb").touch()
    assert env.default_db() == "DiveMate.ddb"
    (tmp_path / "PanDive.ddb").touch()
    assert env.default_db() == "PanDive.ddb"
    monkeypatch.setenv("PANDIVE_DB", "/x/y.ddb")
    assert env.default_db() == "/x/y.ddb"


def test_remote_candidates():
    assert _candidates(None) == ["PanDive-latest.ddb.gz", "PanDive-latest.ddb",
                                 "DiveMate.ddb.gz", "DiveMate.ddb"]
    assert _candidates("a.ddb") == ["a.ddb.gz", "a.ddb"]
    assert _candidates("a.ddb.gz") == ["a.ddb.gz"]

"""group --agg: parsing the spec and folding a per-dive value per group."""

import pytest

from pandive import query
from pandive.db import LogBook


def test_group_aggregate_spec():
    label, fold, get = query.group_aggregate("AVG( gasleft )")
    assert label == "avg(gasleft)"
    assert fold([1, 3]) == 2
    label, fold, get = query.group_aggregate("max(sum(endbar))")
    assert label == "max(sum(endbar))"
    assert get({"tanks": [{"PresE": 50}, {"PresE": 70}]}) == 120


@pytest.mark.parametrize("bad", ["avg(endbar)", "avg(place)", "median(sac)",
                                 "gasleft", "avg(nope)"])
def test_group_aggregate_rejects(bad):
    with pytest.raises(ValueError):
        query.group_aggregate(bad)


def _fake_db(recs, buddies):
    db = LogBook.__new__(LogBook)
    db._buddies = buddies
    db.dives = lambda f=None, predicate=None, enrich=False: recs
    return db


def test_group_aggregate_buddies_sorted_by_agg():
    recs = [
        {"ID": 1, "BuddyIDs": "1,2", "v": 10},
        {"ID": 2, "BuddyIDs": "1", "v": 30},
        {"ID": 3, "BuddyIDs": "2", "v": None},   # no data: counted, not folded
        {"ID": 4, "BuddyIDs": "3", "v": None},
    ]
    db = _fake_db(recs, {1: "Ana", 2: "Bea", 3: "Cris"})
    _, fold, _ = query.group_aggregate("avg(sac)")
    rows = db.group_aggregate("buddy", lambda r: r["v"], fold)
    assert rows == [
        {"value": "Ana", "dives": 2, "agg": 20},
        {"value": "Bea", "dives": 2, "agg": 10},
        {"value": "Cris", "dives": 1, "agg": None},   # no data sorts last
    ]
    assert [r["value"] for r in db.group_aggregate(
        "buddy", lambda r: r["v"], fold, order="value", limit=2)] == ["Ana", "Bea"]

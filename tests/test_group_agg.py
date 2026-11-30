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


def test_group_aggregate_direction():
    recs = [{"ID": 1, "BuddyIDs": "1", "v": 10},
            {"ID": 2, "BuddyIDs": "2", "v": 30},
            {"ID": 3, "BuddyIDs": "3", "v": None}]
    db = _fake_db(recs, {1: "Ana", 2: "Bea", 3: "Cris"})
    _, fold, _ = query.group_aggregate("avg(sac)")
    order = lambda **kw: [r["value"] for r in  # noqa: E731
                          db.group_aggregate("buddy", lambda r: r["v"], fold, **kw)]
    assert order() == ["Bea", "Ana", "Cris"]
    assert order(desc=False) == ["Ana", "Bea", "Cris"]   # no data stays last
    assert order(order="value", desc=True) == ["Cris", "Bea", "Ana"]


def test_group_buddies_direction():
    db = LogBook.__new__(LogBook)
    db._buddies = {1: "Ana", 2: "Bea"}
    db._agg_where = lambda f, p: ("", [], False, False)
    db._joins = lambda t, p: ""

    class Conn:
        def execute(self, sql, params):
            return [{"BuddyIDs": "1,2"}, {"BuddyIDs": "1"}]
    db.conn = Conn()
    names = lambda **kw: [r["value"] for r in db.group_buddies(**kw)]  # noqa: E731
    assert names() == ["Ana", "Bea"]
    assert names(desc=False) == ["Bea", "Ana"]
    assert names(order="value", desc=True) == ["Bea", "Ana"]


def test_group_chart_period_fills_gaps(monkeypatch, capsys):
    import argparse

    from pandive import chart, cli
    seen = {}

    def fake_series(xs, ys, **kw):
        seen.update(xs=xs, ys=ys, **kw)
        return ["ok"]
    monkeypatch.setattr(chart, "series_chart", fake_series)
    a = argparse.Namespace(by="year", query=None, query_words=[])
    monkeypatch.setattr(cli, "_describe_filters", lambda a: "all dives")
    rows = [{"value": "2021", "agg": 14}, {"value": "2019", "agg": 19}]
    cli._group_chart(a, rows, "agg", "min(watertemp)")
    assert seen["ys"] == [19, None, 14]          # 2020 has no data -> gap
    assert [lbl for _, lbl in seen["xticks"]] == ["2019", "2020", "2021"]
    assert seen["int_y"] is True
    assert seen["gaps"] is True


def test_chart_segments():
    from pandive.chart import _segments
    assert _segments([0, 1, 2, 3, 4], [1, None, 3, 4, None]) == [[(0, 1)], [(2, 3), (3, 4)]]

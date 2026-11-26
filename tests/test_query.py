"""Tests for the --query filter language (pure parser + evaluator, no DB)."""

import pytest

from pandive import query as q
from pandive.query import And, Compare, Flag, Not, Or


def P(expr):
    """Parsed query's filter-expression AST."""
    return q.parse(expr).expr


# a representative enriched dive record, as LogBook.dives() produces it
REC = {
    "Number": 500,
    "Place": "El Toro. Boya 3",
    "Country": "Spain",
    "Region": "Mallorca",
    "Comments": "great #cave dive",
    "Depth": 28.0,
    "DepthAvg": 18.0,
    "Divetime": 55.0,
    "Watertemp": 14.0,
    "Airtemp": 25.0,
    "O2": 32.0,
    "SAC": 15.2,
    "Water": 1,                 # salt
    "Entrytime": "19:30:00",    # night
    "Divedate": "2025-08-10",   # a Sunday -> weekend
    "Buddy": None,
    "buddies": ["Isa Rey"],
    "tank_sizes": [15.0],
}


def ev(expr, rec=REC):
    return q.predicate(expr)(rec)


# --- parsing / structure ---------------------------------------------------

def test_precedence_or_binds_looser_than_and():
    ast = P("depth=1 and number=2 or o2=3")
    assert isinstance(ast, Or)
    assert isinstance(ast.items[0], And)


def test_parentheses_override_precedence():
    ast = P("depth=1 and (number=2 or o2=3)")
    assert isinstance(ast, And)
    assert isinstance(ast.items[1], Or)


def test_and_or_flatten():
    assert len(P("depth=1 and number=2 and o2=3").items) == 3
    assert len(P("depth=1 or number=2 or o2=3").items) == 3


def test_not_and_flag():
    assert P("not night") == Not(Flag("night"))


def test_keywords_case_insensitive():
    assert isinstance(P("depth=1 AND number=2"), And)
    assert isinstance(P("depth=1 Or number=2"), Or)


def test_quoted_value_keeps_spaces():
    assert P('place="el toro"') == Compare("place", "=", "el toro")
    assert P("place='el toro'") == Compare("place", "=", "el toro")


def test_bareword_accents():
    assert P("region=Palamós") == Compare("region", "=", "Palamós")


# --- text operators --------------------------------------------------------

def test_eq_and_tilde_both_mean_contains():
    # = and ~ are synonyms: substring, case-insensitive
    assert ev("region=mall") is True
    assert ev("region~mall") is True
    assert ev("region=MALL") is True
    assert ev("place=toro") is True
    assert ev("place~toro") is True
    assert ev("place=shark") is False


def test_double_eq_is_exact():
    assert ev("region==Mallorca") is True
    assert ev("region==mallorca") is True          # case-insensitive
    assert ev("region==mall") is False             # not a substring match
    assert ev("place==toro") is False              # full value is "El Toro. Boya 3"


def test_accent_insensitive():
    rec = {"buddies": ["Tomás Pines"], "Place": "Palamós"}
    assert q.predicate("buddy~tomas")(rec) is True
    assert q.predicate("buddy~tomàs")(rec) is True
    assert q.predicate("place~palamos")(rec) is True
    assert q.predicate('place=="palamos"')(rec) is True   # exact, accent-folded
    assert q.predicate("buddy~shark")(rec) is False


def test_text_negations():
    assert ev("region!=mall") is False             # !=/!~ = does not contain
    assert ev("region!~mall") is False
    assert ev("region!=catalunya") is True
    assert ev("region!==Mallorca") is False        # !== = not exact
    assert ev("region!==mall") is True


# --- number / date operators ----------------------------------------------

@pytest.mark.parametrize("expr,expected", [
    ("maxdepth>=10", True), ("maxdepth>30", False), ("depth=28", True),
    ("depth!=28", False), ("watertemp<16", True), ("sac<18", True),
    ("divetime>=55", True),
])
def test_number_ops(expr, expected):
    assert ev(expr) is expected


def test_date_ops():
    assert ev("date>=2025-01-01") is True
    assert ev("date<2025-01-01") is False
    assert ev("date=2025-08-10") is True


def test_year_derived():
    assert ev("year=2025") is True
    assert ev("year<2025") is False


def test_period_expands_to_date_range():
    # REC date is 2025-08-10
    assert ev('period=2025') is True
    assert ev('period=2024') is False
    assert ev('period!=2024') is True
    assert ev('period="month 2025-08"') is True
    # expands to a date-range AND node, not a 'period' field
    assert P("period=2025") == And(
        [Compare("date", ">=", "2025-01-01"), Compare("date", "<=", "2025-12-31")])


def test_period_errors():
    with pytest.raises(ValueError, match="only supports = and !="):
        P("period~2024")
    with pytest.raises(ValueError, match="invalid period"):
        P("period=nonsense")


# --- multi-valued + derived fields ----------------------------------------

def test_multivalued_tank_and_buddy():
    assert ev("tank=15") is True
    assert ev("tank=12") is False
    assert ev("buddy~isa") is True


def test_tag_field():
    assert ev("tag=cave") is True        # record has "#cave" in comments
    assert ev("tag~cav") is True
    assert ev("tag=sidemount") is False
    assert ev("not tag=cave") is False


def test_tag_field_matches_structured_db_tags():
    # Pandive's structured tags ride along as 'db_tags'; the filter sees both
    rec = {**REC, "Comments": "", "db_tags": ["sidemount", "deco"]}
    assert ev("tag=sidemount", rec) is True
    assert ev("tag=deco", rec) is True
    assert ev("tag=cave", rec) is False


def test_bool_flags_and_equality():
    assert ev("night") is True
    assert ev("weekend") is True
    assert ev("not night") is False
    assert ev("night=true") is True
    assert ev("night=false") is False


def test_water_mapping():
    assert ev("water=salt") is True
    assert ev("water=fresh") is False


# --- composition -----------------------------------------------------------

def test_implicit_and_by_juxtaposition():
    # adjacent terms with no operator mean AND
    assert P("region~mall period=2025") == P("region~mall and period=2025")
    assert P("night weekend depth>30") == And(
        [Flag("night"), Flag("weekend"), Compare("depth", ">", "30")])
    assert ev("place~toro region=Mallorca") is True
    assert ev("place~toro region=Catalunya") is False
    # mixes with explicit or/parentheses
    assert ev("region=Mallorca (place~toro or place~cala)") is True


def test_full_expression():
    assert ev("(region=Mallorca and place~toro) or region=Catalunya") is True
    assert ev("region=Catalunya or (depth>30 and night)") is False


# --- missing values --------------------------------------------------------

def test_missing_values_are_safe():
    empty = {"Depth": None, "Region": None, "buddies": [], "tank_sizes": []}
    assert q.predicate("region=mallorca")(empty) is False
    assert q.predicate("region!=mallorca")(empty) is True   # NULL != x -> kept
    assert q.predicate("depth>10")(empty) is False
    assert q.predicate("tank=15")(empty) is False


# --- errors ----------------------------------------------------------------

def test_unknown_field():
    with pytest.raises(ValueError, match="unknown query field"):
        P("bogus=1")


def test_bad_operator_for_kind():
    with pytest.raises(ValueError, match="not valid for text field"):
        P("region<5")
    with pytest.raises(ValueError, match="not valid for field"):
        P("depth~foo")


def test_syntax_error():
    with pytest.raises(ValueError, match="invalid query"):
        P("region=")


def test_empty_query():
    with pytest.raises(ValueError, match="empty query"):
        P("   ")


def test_number_type_error_at_eval():
    with pytest.raises(ValueError, match="expected a number"):
        ev("maxdepth>=abc")


# --- sort / limit directives -----------------------------------------------

def test_sort_directive_defaults_desc():
    r = q.parse("region~mallorca sort depth")
    assert r.sort == "depth" and r.desc is True
    assert r.expr == Compare("region", "~", "mallorca")


def test_sort_asc_desc():
    assert q.parse("sort sac asc").desc is False
    assert q.parse("sort sac desc").desc is True


def test_limit_directive():
    r = q.parse("depth>20 limit 5")
    assert r.limit == 5 and r.expr == Compare("depth", ">", "20")


def test_directives_only_no_filter():
    r = q.parse("sort date desc limit 3")
    assert r.expr is None and r.sort == "date" and r.limit == 3
    # predicate of a directives-only query matches everything
    assert q.predicate("sort date limit 3")({"Depth": 1}) is True


def test_sort_and_limit_together():
    r = q.parse("tag=sidemount sort depth asc limit 10")
    assert r.sort == "depth" and r.desc is False and r.limit == 10


def test_sort_bad_field():
    with pytest.raises(ValueError, match="unknown query field"):
        q.parse("sort bogus")


def test_limit_must_be_positive():
    with pytest.raises(ValueError, match="limit must be"):
        q.parse("limit 0")


def test_sort_limit_words_are_reserved_but_valid_as_values():
    assert q.parse("place=sort").expr == Compare("place", "=", "sort")


def test_sort_key_date_tiebreaks_by_entrytime():
    key = q.sort_key("date")
    morning = {"Divedate": "2026-08-28", "Entrytime": "11:31"}
    evening = {"Divedate": "2026-08-28", "Entrytime": "16:45"}
    nextday = {"Divedate": "2026-08-29", "Entrytime": "09:00"}
    rows = [evening, nextday, morning]
    assert sorted(rows, key=key) == [morning, evening, nextday]
    # newest-first (list default) keeps same-day dives in reverse time order
    assert sorted(rows, key=key, reverse=True) == [nextday, evening, morning]


def test_sort_key_date_handles_missing_entrytime():
    key = q.sort_key("date")
    no_time = {"Divedate": "2026-08-28"}
    with_time = {"Divedate": "2026-08-28", "Entrytime": "11:31"}
    # missing Entrytime sorts before any time, never raises
    assert sorted([with_time, no_time], key=key) == [no_time, with_time]
    assert key({"Entrytime": "11:31"}) is None  # no Divedate -> None


# --- per-tank fields --------------------------------------------------------

TWO_TANKS = dict(REC, tanks=[
    {"Tanksize": 24.0, "O2": 27.0, "He": 25.0, "PresS": 200.0, "PresE": 75.0, "Name": None},
    {"Tanksize": 7.0, "O2": 100.0, "He": 0.0, "PresS": 200.0, "PresE": 150.0, "Name": None},
], tank_sizes=[24.0, 7.0])


@pytest.mark.parametrize("o2,he,name", [
    (21, 0, "Air"), (None, None, "Air"), (0, 0, "Air"), (32, 0, "EAN32"),
    (100, 0, "O2"), (99, 0, "O2"), (21, 35, "Tx21/35"), (27.5, 0, "EAN27.5"),
])
def test_gas_name(o2, he, name):
    assert q.gas_name(o2, he) == name


def test_gas_matches_any_tank():
    assert ev("gas=O2", TWO_TANKS) is True
    assert ev("gas==Tx27/25", TWO_TANKS) is True
    assert ev("mix=EAN32", TWO_TANKS) is False
    assert ev("gas=air", dict(REC, tanks=[{"O2": 21.0}])) is True


def test_tank_numbers_any_tank():
    assert ev("he>0", TWO_TANKS) is True
    assert ev("o2>=100", TWO_TANKS) is True
    assert ev("endbar<100", TWO_TANKS) is True
    assert ev("endbar<50", TWO_TANKS) is False
    assert ev("startbar=200", TWO_TANKS) is True


def test_o2_falls_back_to_primary_without_tanks():
    assert ev("o2=32") is True                     # REC has no tank rows


def test_unrecorded_pressures_are_missing():
    rec = dict(REC, tanks=[{"Tanksize": 15.0, "O2": 32.0, "PresS": 0.0, "PresE": None}])
    assert q.FIELDS["endbar"].get(rec) == []
    assert ev("endbar<50", rec) is False


def test_sort_by_endbar_uses_smallest_tank():
    assert q.sort_key("endbar")(TWO_TANKS) == 75.0


def test_gasleft_and_gasused_litres():
    assert q.FIELDS["gasleft"].get(TWO_TANKS) == 75 * 24 + 150 * 7
    assert q.FIELDS["gasused"].get(TWO_TANKS) == 125 * 24 + 50 * 7
    assert ev("gasleft>2500", TWO_TANKS) is True
    assert q.sort_key("gasleft")(TWO_TANKS) == 2850


def test_gasleft_skips_tanks_without_data():
    rec = dict(REC, tanks=[{"Tanksize": 15.0, "PresS": 200.0, "PresE": 70.0},
                           {"Tanksize": 7.0, "PresS": None, "PresE": None}])
    assert q.FIELDS["gasleft"].get(rec) == 1050
    assert q.FIELDS["gasused"].get(rec) == 1950
    assert q.FIELDS["gasleft"].get(REC) is None     # no tanks at all


# --- aggregates ---------------------------------------------------------------

@pytest.mark.parametrize("expr,expected", [
    ("sum(endbar)=225", True), ("sum(endbar)>300", False),
    ("max(o2)=100", True), ("min(o2)=27", True), ("avg(endbar)=112.5", True),
    ("count(gas)=2", True), ("count(buddy)=1", True), ("SUM(endbar)>200", True),
])
def test_aggregate_filters(expr, expected):
    assert ev(expr, TWO_TANKS) is expected


def test_aggregate_sort_and_directive():
    query = q.parse("count(gas)>1 sort sum(endbar) asc")
    assert query.sort == "sum(endbar)" and query.desc is False
    assert q.sort_key("sum(endbar)")(TWO_TANKS) == 225


def test_aggregate_empty_values():
    assert q.resolve_field("sum(endbar)").get(REC) is None
    assert q.resolve_field("count(gas)").get(REC) == 0


def test_not_with_parens_is_not_a_function():
    assert ev("not(night)") is False


@pytest.mark.parametrize("expr,msg", [
    ("sum(depth)>1", "multi-valued"),
    ("sum(gas)>1", "number field"),
    ("foo(endbar)>1", "unknown function"),
    ("sum(nope)>1", "unknown query field"),
])
def test_aggregate_errors(expr, msg):
    with pytest.raises(ValueError, match=msg):
        q.parse(expr)


def test_parens_inside_quoted_values_are_not_calls():
    assert ev('place="toro(boya)"') is False

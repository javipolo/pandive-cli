"""Command-line frontend for the PanDive query library."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys

from . import query
from .dates import format_date_es
from .db import DiveFilter, LogBook, sample_profile
from .env import DEFAULT_DB_NAME, default_db, getenv

DEFAULT_DB = default_db()


def _add_filter_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("-q", "--query", metavar="EXPR",
                   help="filter expression, e.g. '(region=Mallorca and place~toro) "
                        "or depth>=30'. Operators: text = ~ (contains) == (exact) "
                        "!= !~ !==; numbers/date = != < <= > >=; booleans "
                        "night/weekend; period=\"last year\". Also 'sort FIELD "
                        "[asc|desc]' and 'limit N' (used by `list`). "
                        "Full reference: `pdive query-help`.")
    # the query can also be given as bare trailing words (no quotes needed), e.g.
    # `graph count tag=sidemount region=mallorca`. On `list`, a leading N-M dive
    # range is taken first. Joins with -q/--query (if both given) using AND.
    p.add_argument("query_words", nargs="*", metavar="QUERY",
                   help="query expression as bare words (no quotes needed); "
                        "joins with -q/--query if both are given")
    # scope flags: these pick which dives the query even sees, so they cannot be
    # expressed inside the query itself.
    p.add_argument("--include-deleted", action="store_true",
                   help="include dives DiveMate soft-deleted (Status=2)")
    p.add_argument("--diver", type=int, metavar="ID",
                   help="restrict to this DiverID (default: the owner / most dives)")
    p.add_argument("--all-divers", action="store_true",
                   help="include every diver profile, not just yours")


def parse_number_range(s: str) -> tuple[int | None, int | None]:
    """'100-130' -> (100, 130); '100' -> (100, 100); '100-' -> (100, None);
    '-130' -> (None, 130). Raises ValueError on anything else."""
    s = s.strip()
    try:
        if "-" in s:
            lo_s, hi_s = s.split("-", 1)
            lo = int(lo_s) if lo_s.strip() else None
            hi = int(hi_s) if hi_s.strip() else None
            if lo is None and hi is None:
                raise ValueError
            return lo, hi
        n = int(s)
        return n, n
    except ValueError:
        raise ValueError(
            f"invalid dive range {s!r} (use N, N-M, N-, or -M)") from None


def _filter_from_args(a: argparse.Namespace) -> DiveFilter:
    """Build the SQL-level DiveFilter: only the scope (diver / deleted) and the
    `list` dive-number range. Every dive attribute is filtered by the query."""
    number_from, number_to = None, None
    if getattr(a, "range", None):
        number_from, number_to = parse_number_range(a.range)
    return DiveFilter(
        number_from=number_from, number_to=number_to,
        include_deleted=a.include_deleted,
        diver=a.diver, all_divers=a.all_divers,
    )


_RANGE_RE = re.compile(r"^(\d+-?\d*|-\d+)$")


def _looks_like_range(tok: str) -> bool:
    """A dive-number range token: N, N-M, N-, or -M (used by `list`)."""
    return bool(_RANGE_RE.match(tok))


# one `field op value` chunk, used to re-quote a value the shell split or merged
# (e.g. `period='last year'` -> one token, or `period=last year` -> two tokens).
_CMP_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*(!==|==|>=|<=|!=|!~|=|~|>|<)\s*(.+?)\s*$")
# words that must never be swallowed into a value during repair: boolean
# connectives and the sort/limit directive keywords
_KEYWORDS = {"and", "or", "not", "sort", "limit", "asc", "desc"}


def _parses(s: str) -> bool:
    try:
        query.parse(s)
        return True
    except ValueError:
        return False


def _absorbable(tok: str) -> bool:
    """A bare word that can be part of a preceding value: not a keyword, not a new
    comparison, no operators/parens/quotes of its own."""
    if tok.lower() in _KEYWORDS or _CMP_RE.match(tok):
        return False
    return not any(c in tok for c in "()=~<>!\"'")


def _regroup(toks: list[str]) -> str:
    """Rebuild a query from shell word-tokens, gathering a comparison's value from
    the following bare words and quoting it — so `period=last year` becomes
    `period="last year"`. Only used as a fallback when the plain join fails."""
    out: list[str] = []
    i, n = 0, len(toks)
    while i < n:
        m = _CMP_RE.match(toks[i])
        if not m:
            out.append(toks[i])
            i += 1
            continue
        field, op, val = m.group(1), m.group(2), m.group(3)
        if len(val) >= 2 and val[0] in "\"'" and val[-1] == val[0]:
            out.append(toks[i])        # value already quoted
            i += 1
            continue
        parts, j = [val], i + 1
        while j < n and _absorbable(toks[j]):
            parts.append(toks[j])
            j += 1
        value = " ".join(parts)
        if '"' not in value:
            out.append(f'{field}{op}"{value}"')
        elif "'" not in value:
            out.append(f"{field}{op}'{value}'")
        else:
            out.append(f"{field}{op}{value}")
        i = j
    return " ".join(out)


def _query_text(a: argparse.Namespace) -> str | None:
    """The effective query string from the -q/--query flag and any bare trailing
    QUERY words. When both are already valid they combine with AND (parens keep
    precedence); otherwise the whole token stream is regrouped so shell-split or
    shell-merged multi-word values (`period=last year`, `region='costa brava'`)
    still work."""
    flag = getattr(a, "query", None)
    words = list(getattr(a, "query_words", None) or [])
    if not flag and not words:
        return None
    words_str = " ".join(words)
    # fast path: each piece already valid -> AND-combine, preserving precedence
    if (flag is None or _parses(flag)) and (not words or _parses(words_str)):
        pieces = ([flag] if flag else []) + ([words_str] if words else [])
        combined = pieces[0] if len(pieces) == 1 else " and ".join(f"({p})" for p in pieces)
        if _parses(combined):
            return combined
    # repair path: treat everything as one token stream
    toks = ([flag] if flag else []) + words
    joined = " ".join(toks)
    if _parses(joined):
        return joined
    regrouped = _regroup(toks)
    return regrouped if _parses(regrouped) else joined


def _parse_query(a: argparse.Namespace):
    """The parsed query.Query (expr + sort/limit) for this invocation, or None."""
    text = _query_text(a)
    return query.parse(text) if text else None


def _predicate_from_args(a: argparse.Namespace):
    """Compile the effective query into a `(dive_record) -> bool` callable,
    or None when no filter expression was given."""
    q = _parse_query(a)
    if q is None or q.expr is None:
        return None
    return lambda rec: query.match(q.expr, rec)


def _plural(word: str) -> str:
    if word.endswith("y"):
        return word[:-1] + "ies"
    return word + "s"


def _describe_filters(a: argparse.Namespace) -> str:
    """Human-readable summary of the active filters (query + scope)."""
    p = []
    if getattr(a, "range", None):
        lo, hi = parse_number_range(a.range)
        if lo is not None and hi is not None and lo == hi:
            p.append(f"#{lo}")
        else:
            p.append(f"#{lo if lo is not None else '…'}–{hi if hi is not None else '…'}")
    qtext = _query_text(a)
    if qtext:
        p.append(f"query '{qtext}'")
    if a.all_divers:
        p.append("all divers")
    elif a.diver is not None:
        p.append(f"diver {a.diver}")
    if a.include_deleted:
        p.append("incl. deleted")
    return ", ".join(p) if p else "all dives"


def _header(text: str) -> None:
    """Print a header line, dimmed when writing to a terminal."""
    if sys.stdout.isatty():
        print(f"\033[2m{text}\033[0m")
    else:
        print(text)


# Per-column unit suffix (shown in list output) and whether to round to a
# whole number. Keys are column names as returned by the DB.
COLUMN_UNITS = {
    "Depth": "m",
    "DepthAvg": "m",
    "Divetime": "min",
    "Tanksize": "L",
    "Watertemp": "°C",
    "Airtemp": "°C",
    "O2": "%",
    "SAC": "L/min",
    "GasLeft": "L",
    "GasUsed": "L",
}
COLUMN_ROUND_INT = {"Divetime", "GasLeft", "GasUsed"}
COLUMN_ROUND_1 = {"SAC"}  # round to 1 decimal for display
# columns where a stored 0 means "no data" and should render blank, not "0".
# (Temperatures are excluded: their missing value is the -300 sentinel, so a
# stored 0 is a genuine 0 °C.)
COLUMN_ZERO_IS_EMPTY = {"Tanksize", "DepthAvg", "O2", "Weight"}


def _join_multi(vals) -> str | None:
    return ", ".join(str(v) for v in vals) if vals else None


def _join_nums(vals, unit: str = "") -> str | None:
    """Per-tank numbers for a column: '200 / 180', with an optional unit."""
    return " / ".join(f"{v:g}{unit}" for v in vals) if vals else None


def _tanks_cell(r: dict) -> str | None:
    """One-line summary of a dive's tanks: '24L EAN30 200→100 + 7L O2'."""
    out = []
    for t in r.get("tanks") or []:
        parts = []
        if t.get("Tanksize"):
            parts.append(f"{t['Tanksize']:g}L")
        parts.append(query.gas_name(t.get("O2"), t.get("He")))
        if t.get("PresS") or t.get("PresE"):
            ps = f"{t['PresS']:g}" if t.get("PresS") else "?"
            pe = f"{t['PresE']:g}" if t.get("PresE") else "?"
            parts.append(f"{ps}→{pe}")
        out.append(" ".join(parts))
    return " + ".join(out) or None


def _field(name: str):
    """A column getter that reuses a query field's getter."""
    return query.FIELDS[name].get


# `list --columns` registry: user token (lowercase, aliases included) ->
# (table header, value getter). Headers match the COLUMN_* formatting dicts
# above so units/rounding keep working. Multi-valued fields reuse the query
# registry getters and are joined for display.
_LIST_COLUMNS: dict[str, tuple[str, object]] = {
    "number":    ("Number", lambda r: r.get("Number")),
    "date":      ("Divedate", lambda r: r.get("Divedate")),
    "divedate":  ("Divedate", lambda r: r.get("Divedate")),
    "entrytime": ("Entrytime", lambda r: r.get("Entrytime")),
    "place":     ("Place", lambda r: r.get("Place")),
    "region":    ("Region", lambda r: r.get("Region")),
    "country":   ("Country", lambda r: r.get("Country")),
    "depth":     ("Depth", lambda r: r.get("Depth")),
    "maxdepth":  ("Depth", lambda r: r.get("Depth")),
    "avgdepth":  ("DepthAvg", lambda r: r.get("DepthAvg")),
    "depthavg":  ("DepthAvg", lambda r: r.get("DepthAvg")),
    "divetime":  ("Divetime", lambda r: r.get("Divetime")),
    "time":      ("Divetime", lambda r: r.get("Divetime")),
    "tanksize":  ("Tanksize", lambda r: r.get("Tanksize")),
    "tank":      ("Tanksize", lambda r: r.get("Tanksize")),
    "watertemp": ("Watertemp", lambda r: r.get("Watertemp")),
    "temp":      ("Watertemp", lambda r: r.get("Watertemp")),
    "airtemp":   ("Airtemp", lambda r: r.get("Airtemp")),
    "o2":        ("O2", lambda r: _join_nums(_field("o2")(r), "%")),
    "he":        ("He", lambda r: _join_nums(_field("he")(r), "%")),
    "gas":       ("Gas", lambda r: " + ".join(_field("gas")(r)) or None),
    "mix":       ("Gas", lambda r: " + ".join(_field("gas")(r)) or None),
    "startbar":  ("StartBar", lambda r: _join_nums(_field("startbar")(r))),
    "endbar":    ("EndBar", lambda r: _join_nums(_field("endbar")(r))),
    "tanks":     ("Tanks", _tanks_cell),
    "gasleft":   ("GasLeft", lambda r: _field("gasleft")(r)),
    "gasused":   ("GasUsed", lambda r: _field("gasused")(r)),
    "sac":       ("SAC", lambda r: r.get("SAC")),
    "rmv":       ("SAC", lambda r: r.get("SAC")),
    "buddy":     ("Buddy", lambda r: _join_multi(dict.fromkeys(query._buddies(r)))),
    "buddies":   ("Buddy", lambda r: _join_multi(dict.fromkeys(query._buddies(r)))),
    "tag":       ("Tags", lambda r: _join_multi("#" + t for t in query._tags(r))),
    "tags":      ("Tags", lambda r: _join_multi("#" + t for t in query._tags(r))),
    "comment":   ("Comments", lambda r: r.get("Comments")),
    "comments":  ("Comments", lambda r: r.get("Comments")),
    "water":     ("Water", lambda r: query._water(r)),
    "year":      ("Year", lambda r: query._year(r)),
}

# tokens whose value needs the buddy/tag/tank enrichment kept on the rows
_ENRICH_COLUMNS = {"buddy", "buddies", "tag", "tags", "o2", "he", "gas", "mix",
                   "startbar", "endbar", "tanks", "gasleft", "gasused"}

DEFAULT_LIST_COLUMNS = ["number", "date", "entrytime", "place", "depth",
                        "divetime", "tanksize", "watertemp", "sac"]


def _aggregate_column(token: str) -> tuple[str, object] | None:
    """A `sum(endbar)`-style column: the query aggregate, rounded for display."""
    if not query.is_aggregate(token):
        return None
    spec = query.resolve_field(token)          # raises ValueError if invalid

    def get(r: dict):
        v = spec.get(r)
        return round(v, 1) if isinstance(v, float) else v

    return spec.key, get


def _uses_tanks_or_buddies(token: str) -> bool:
    t = token.strip().lower()
    return t in _ENRICH_COLUMNS or query.is_aggregate(t)


def _resolve_column(token: str) -> tuple[str, object]:
    col = _LIST_COLUMNS.get(token.strip().lower()) or _aggregate_column(token)
    if col is None:
        allowed = ", ".join(sorted(_LIST_COLUMNS))
        raise ValueError(f"unknown column {token!r}. Columns: {allowed}, "
                         f"or an aggregate such as sum(endbar)")
    return col


def _print_table(rows: list[dict], cols: list[str],
                 units: dict[str, str] | None = None) -> None:
    if not rows:
        print("(no results)")
        return
    units = units or {}
    cells = {
        c: [_fmt_cell(c, r.get(c), units) for r in rows]
        for c in cols
    }
    widths = {c: max([len(c)] + [len(v) for v in cells[c]]) for c in cols}
    header = "  ".join(c.ljust(widths[c]) for c in cols)
    print(header)
    print("  ".join("-" * widths[c] for c in cols))
    for i in range(len(rows)):
        print("  ".join(cells[c][i].ljust(widths[c]) for c in cols))


def _fmt_cell(col: str, v, units: dict[str, str]) -> str:
    if v is None or v == "" or (col in COLUMN_ZERO_IS_EMPTY and v == 0):
        return "—"
    # show entry time as HH:MM, dropping stored seconds
    if col == "Entrytime" and isinstance(v, str) and len(v) >= 5:
        return v[:5]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if col in COLUMN_ROUND_INT:
            num = round(v)
        elif col in COLUMN_ROUND_1:
            num = round(v, 1)
        else:
            num = v
        s = f"{num:g}" if isinstance(num, float) else str(num)
        unit = units.get(col)
        return f"{s} {unit}" if unit else s
    return _fmt(v)


def _fmt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:g}"
    if isinstance(v, str):
        return format_date_es(v)  # ISO dates -> DD-MM-YYYY, else unchanged
    return str(v)


def cmd_list(db: LogBook, a: argparse.Namespace) -> None:
    # a leading N-M token is the dive-number range; the rest is the query
    words = list(a.query_words or [])
    a.range = words.pop(0) if words and _looks_like_range(words[0]) else None
    a.query_words = words
    f = _filter_from_args(a)
    q = _parse_query(a)
    pred = (lambda rec: query.match(q.expr, rec)) if (q and q.expr is not None) else None
    tokens = a.columns.split(",") if a.columns else DEFAULT_LIST_COLUMNS
    try:
        cols = [_resolve_column(t) for t in tokens]   # (header, getter) pairs
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        raise SystemExit(2) from None
    # buddy/tag columns live in helper keys the query strips unless we ask to keep
    need_enrich = (not a.json) and any(_uses_tanks_or_buddies(t) for t in tokens)
    rows = db.dives(f, predicate=pred, enrich=need_enrich)
    # sort: query `sort FIELD [asc|desc]`, default newest-first by date
    sort_field = q.sort if (q and q.sort) else "date"
    desc = q.desc if (q and q.sort) else True
    key = query.sort_key(sort_field)
    present = [r for r in rows if key(r) is not None]
    missing = [r for r in rows if key(r) is None]
    present.sort(key=key, reverse=desc)
    rows = present + missing          # missing values always last
    if q and q.limit:
        rows = rows[:q.limit]
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    headers = [h for h, _ in cols]
    data = [{h: g(r) for h, g in cols} for r in rows]
    _header(f"Dives — {_describe_filters(a)}")
    _print_table(data, headers, units=COLUMN_UNITS)
    print(f"\n{len(rows)} dive(s)")


# the `info` detail view, grouped into sections (a rule is drawn between them).
# Each entry is (label, column, unit); "Buddies" and "Tanks" are rendered
# specially from the dive's resolved buddy list and tanks.
_INFO_SECTIONS = [
    [("Date", "Divedate", ""),
     ("Entry time", "Entrytime", "")],
    [("Place", "Place", ""),
     ("Region", "Region", ""),
     ("Country", "Country", ""),
     ("Buddies", "__buddies__", "")],
    [("Dive time", "Divetime", "min"),
     ("Max depth", "Depth", "m"),
     ("Avg depth", "DepthAvg", "m"),
     ("Water temp", "Watertemp", "°C")],
    [("Tanks", "__tanks__", ""),
     ("SAC (RMV)", "SAC", "L/min")],
    [("Tags", "__tags__", "")],
]

_INFO_LABEL_W = 13


def _info_scalar(label: str, v, unit: str) -> str | None:
    """Render one 'label value' line, or None when there is no value."""
    if v in (None, "", 0):
        return None
    if isinstance(v, str):
        v = format_date_es(v)  # ISO date -> DD-MM-YYYY, else unchanged
    elif isinstance(v, float):
        v = f"{round(v, 1):g}"
    txt = f"{v} {unit}".strip() if unit else str(v)
    return f"{label:<{_INFO_LABEL_W}} {txt}"


def _info_tanks(r: dict) -> list[str]:
    out = []
    for i, t in enumerate(r.get("tanks") or [], 1):
        parts = []
        if t.get("Tanksize"):
            parts.append(f"{t['Tanksize']:g} L")
        if t.get("O2"):
            parts.append(f"O₂ {t['O2']:g}%")
        if t.get("He"):
            parts.append(f"He {t['He']:g}%")
        if t.get("PresS") and t.get("PresE"):
            parts.append(f"{t['PresS']:g}→{t['PresE']:g} bar")
        if t.get("Name"):
            parts.append(str(t["Name"]))
        if parts:
            out.append(f"{'Tank ' + str(i):<{_INFO_LABEL_W}} {'  '.join(parts)}")
    return out


def _info_rule() -> str:
    rule = "─" * (_INFO_LABEL_W + 14)
    return f"\033[2m{rule}\033[0m" if sys.stdout.isatty() else rule


def _print_dive(r: dict) -> None:
    rendered: list[list[str]] = []
    for section in _INFO_SECTIONS:
        lines: list[str] = []
        for label, col, unit in section:
            if col == "__buddies__":
                buddies = r.get("buddies") or ([r["Buddy"]] if r.get("Buddy") else [])
                if buddies:
                    lines.append(f"{label:<{_INFO_LABEL_W}} {', '.join(buddies)}")
            elif col == "__tanks__":
                lines.extend(_info_tanks(r))
            elif col == "__tags__":
                tags = r.get("tags") or []
                if tags:
                    lines.append(f"{label:<{_INFO_LABEL_W}} {', '.join(tags)}")
            else:
                line = _info_scalar(label, r.get(col), unit)
                if line:
                    lines.append(line)
        if lines:
            rendered.append(lines)

    print(_dive_title(r))
    for lines in rendered:
        print(_info_rule())
        for line in lines:
            print(line)
    if r.get("Comments"):
        print(_info_rule())
        print(r["Comments"])


def _dive_title(r: dict) -> str:
    """'<number> - <place>' header for a dive (number alone if no place)."""
    num = str(r.get("Number") or "").strip()
    place = (r.get("Place") or "").strip()
    return f"{num} - {place}" if (num and place) else (num or place)


def _resolve_number(db: LogBook, a: argparse.Namespace) -> int | None:
    """Dive number from the N argument: a number, 'last' or 'first' (None if the
    logbook has no dives)."""
    tok = str(a.number).strip().lower()
    if tok in ("last", "latest", "first", "oldest"):
        return db.boundary_number(tok in ("last", "latest"), diver=a.diver,
                                  all_divers=a.all_divers,
                                  include_deleted=a.include_deleted)
    try:
        return int(a.number)
    except ValueError:
        raise ValueError(
            f"invalid dive {a.number!r} (a number, 'last' or 'first')") from None


def cmd_info(db: LogBook, a: argparse.Namespace) -> None:
    number = _resolve_number(db, a)
    if number is None:
        print("no dives")
        return
    rows = db.dive_full(number, diver=a.diver, all_divers=a.all_divers,
                        include_deleted=a.include_deleted)
    prof = db.dive_profile(number, diver=a.diver, all_divers=a.all_divers,
                           include_deleted=a.include_deleted)
    if a.json:
        for r in rows:
            r["profile"] = prof
        print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        return
    if not rows:
        print(f"no dive #{number}")
        return
    for i, r in enumerate(rows):
        if i:
            print("\n" + "-" * 40)
        _print_dive(r)
    from .chart import profile_chart
    if prof:
        title = _dive_title(rows[0])
        print()   # blank line to separate the chart from the dive details
        for line in profile_chart(prof["times"], prof["depths"], prof["temps"],
                                  title=title):
            print(line)
    else:
        print("\n(no depth profile recorded for this dive)")
    if len(rows) > 1:
        print(f"\n({len(rows)} dives share #{number} — "
              f"use --diver ID to pick one)")


# columns `profile` can show: --columns name -> (header, index in a sample row)
PROFILE_COLUMNS = {
    "time": ("time_min", 0),
    "depth": ("depth_m", 1),
    "temp": ("temp_c", 2),
    "ndl": ("ndl_min", 3),
    "tts": ("tts_min", 4),
    "stop": ("stop_m", 5),
}
DEFAULT_PROFILE_COLUMNS = ["time", "depth", "temp"]
# what --chart can draw -> axis label
PROFILE_CHART_LABELS = {
    "depth": "depth (m)", "temp": "temp (°C)", "ndl": "NDL (min)",
    "tts": "TTS (min)", "stop": "stop (m)",
}


def _profile_columns(columns: str | None, added: list[str] | None
                     ) -> list[tuple[str, int | None]]:
    """(header, sample index) pairs for `profile`; the index is None for the empty
    --add-column ones, which go last."""
    by_name = {**PROFILE_COLUMNS, **{v[0]: v for v in PROFILE_COLUMNS.values()}}
    cols: list[tuple[str, int | None]] = []
    for tok in columns.split(",") if columns is not None else DEFAULT_PROFILE_COLUMNS:
        col = by_name.get(tok.strip().lower())
        if col is None:
            raise ValueError(f"unknown profile column {tok.strip()!r} "
                             f"(choose from: {', '.join(PROFILE_COLUMNS)})")
        cols.append(col)
    for name in added or []:
        if not name.strip():
            raise ValueError("--add-column needs a name")
        cols.append((name.strip(), None))
    headers = [h for h, _ in cols]
    for h in headers:
        if headers.count(h) > 1:
            raise ValueError(f"duplicate column {h!r}")
    return cols


def _profile_chart_fields(text: str) -> list[str]:
    fields = [t.strip().lower() for t in text.split(",")]
    for f in fields:
        if f not in PROFILE_CHART_LABELS:
            raise ValueError(f"cannot chart {f!r} "
                             f"(choose from: {', '.join(PROFILE_CHART_LABELS)})")
    if len(fields) > 2 or len(set(fields)) != len(fields):
        raise ValueError("--chart takes one field, or two different ones")
    return fields


def _print_profile_chart(samples: list[tuple], fields: list[str], title: str,
                         number: int) -> None:
    from .chart import samples_chart
    series = {f: [s[PROFILE_COLUMNS[f][1]] for s in samples] for f in fields}
    missing = [f for f in fields if all(v is None for v in series[f])]
    hint = (" (only logged while a deco stop is mandatory)"
            if {"tts", "stop"} & set(missing) else "")
    note = f"no {' or '.join(missing)} data for dive #{number}{hint}"
    if len(missing) == len(fields):
        raise ValueError(note)
    for line in samples_chart(
            [s[0] for s in samples],
            [(PROFILE_CHART_LABELS[f], series[f], f in ("depth", "stop"), f != "temp")
             for f in fields if f not in missing], title=title):
        print(line)
    if missing:
        print(f"({note})")


def cmd_profile(db: LogBook, a: argparse.Namespace) -> None:
    # problems are raised, not printed: stdout is often redirected to a file
    cols = _profile_columns(a.columns, a.add_column)
    chart = _profile_chart_fields(a.chart) if a.chart is not None else None
    if chart and (a.columns is not None or a.add_column):
        raise ValueError("--columns / --add-column do not apply to --chart")
    number = _resolve_number(db, a)
    if number is None:
        raise ValueError("no dives")
    dives = db.dive_full(number, diver=a.diver, include_deleted=a.include_deleted)
    if not dives:
        raise ValueError(f"no dive #{number}")
    prof = db.dive_profile(number, diver=a.diver, include_deleted=a.include_deleted)
    if prof is None:
        raise ValueError(f"no depth profile recorded for dive #{number}")
    samples = sample_profile(prof, a.every)
    if chart and not a.json:
        _print_profile_chart(samples, chart, _dive_title(dives[0]), number)
        return
    headers = [h for h, _ in cols]
    rows = [[None if i is None else s[i] for _, i in cols] for s in samples]
    if a.json:
        print(json.dumps([dict(zip(headers, r, strict=True)) for r in rows],
                         ensure_ascii=False, indent=2))
        return
    cells = [["" if v is None else f"{v:g}" for v in r] for r in rows]
    if a.format == "csv":
        csv.writer(sys.stdout, lineterminator="\n").writerows([headers, *cells])
        return
    md = a.format == "markdown"
    if md:
        headers = [h.replace("|", "\\|") for h in headers]
    widths = [max(len(v) for v in col) for col in zip(headers, *cells, strict=True)]
    # numbers are right-aligned (in Markdown, the rule's trailing colon says so)
    numeric = [i is not None for _, i in cols]
    rule = ["-" * (w - 1) + ":" if md and num else "-" * w
            for w, num in zip(widths, numeric, strict=True)]
    for row in [headers, rule, *cells]:
        padded = [v.rjust(w) if num else v.ljust(w)
                  for v, w, num in zip(row, widths, numeric, strict=True)]
        print(f"| {' | '.join(padded)} |" if md else "  ".join(padded).rstrip())


# numeric fields that `graph` can plot: user alias -> (row key, unit)
GRAPH_FIELDS = {
    "depth": ("Depth", "m"),
    "maxdepth": ("Depth", "m"),
    "avgdepth": ("DepthAvg", "m"),
    "depthavg": ("DepthAvg", "m"),
    "divetime": ("Divetime", "min"),
    "time": ("Divetime", "min"),
    "watertemp": ("Watertemp", "°C"),
    "temp": ("Watertemp", "°C"),
    "sac": ("SAC", "L/min"),
    "rmv": ("SAC", "L/min"),
}


def _fill_periods(labels: list[str], by: str) -> list[str]:
    """Contiguous period labels from min..max so empty periods show as 0."""
    if not labels:
        return []
    if by == "year":
        lo, hi = int(labels[0]), int(labels[-1])
        return [str(y) for y in range(lo, hi + 1)]
    if by == "week":
        # labels are ISO Monday dates; step a week at a time
        import datetime
        lo = datetime.date.fromisoformat(labels[0])
        hi = datetime.date.fromisoformat(labels[-1])
        out, d = [], lo
        while d <= hi:
            out.append(d.isoformat())
            d += datetime.timedelta(days=7)
        return out
    # month: 'YYYY-MM'
    first, last = labels[0], labels[-1]
    y0, m0 = int(first[:4]), int(first[5:7])
    y1, m1 = int(last[:4]), int(last[5:7])
    out = []
    y, m = y0, m0
    while (y, m) <= (y1, m1):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def cmd_graph(db: LogBook, a: argparse.Namespace) -> None:
    key = a.field.strip().lower()
    if key in ("count", "dives"):
        _graph_count(db, a)
        return
    if key not in GRAPH_FIELDS:
        raise ValueError(f"cannot graph {a.field!r}. Fields: "
                         + ", ".join(sorted({f for f, _ in GRAPH_FIELDS.values()})))
    col, unit = GRAPH_FIELDS[key]
    rows = db.dives(_filter_from_args(a), order="Divedate", desc=a.desc,
                    predicate=_predicate_from_args(a))
    # value per dive; a 0 that means "no data" becomes a gap
    ys: list[float | None] = []
    for r in rows:
        v = r.get(col)
        if v in (None, "") or (col in COLUMN_ZERO_IS_EMPTY and v == 0):
            ys.append(None)
        else:
            ys.append(v)
    pairs = [{"date": r["Divedate"], "number": r["Number"], "value": y}
             for r, y in zip(rows, ys, strict=True)]
    if a.json:
        print(json.dumps(pairs, ensure_ascii=False, indent=2))
        return
    if not any(y is not None for y in ys):
        print("(no data to plot)")
        return
    xs = list(range(len(rows)))
    xticks = _date_xticks(rows)
    from .chart import series_chart
    title = f"{col} — {_describe_filters(a)}"
    for line in series_chart(xs, ys, title=title, ylabel=f"{col} ({unit})" if unit
                             else col, xticks=xticks):
        print(line)


def _graph_count(db: LogBook, a: argparse.Namespace) -> None:
    by = (a.by or "month").strip().lower()
    if by not in ("month", "year", "week"):
        raise ValueError("--by must be 'week', 'month' or 'year'")
    filt = _filter_from_args(a)
    rows = db.group_count(by, filt, order="value", predicate=_predicate_from_args(a))
    counts = {r["value"]: r["dives"] for r in rows}
    labels = _fill_periods(sorted(counts), by)
    ys: list[float | None] = [counts.get(lbl, 0) for lbl in labels]
    if a.json:
        print(json.dumps([{"period": lbl, "dives": counts.get(lbl, 0)}
                          for lbl in labels], ensure_ascii=False, indent=2))
        return
    if not labels:
        print("(no data to plot)")
        return
    xs = list(range(len(labels)))
    step = max(1, len(labels) // 8)
    xticks = [(float(i), labels[i]) for i in range(0, len(labels), step)]
    from .chart import series_chart
    # title shows the plotted span (first..last period) plus the active filters
    rest = _describe_filters(a)
    span = f"{labels[0]} to {labels[-1]}"
    title = f"dives per {by} — {span}" + (f", {rest}" if rest != "all dives" else "")
    for line in series_chart(xs, ys, title=title, ylabel="dives",
                             xticks=xticks, color="green+", int_y=True):
        print(line)


def _date_xticks(rows: list[dict], n: int = 6) -> list[tuple[float, str]]:
    """Pick ~n evenly spaced row indices, labelled with their dive date."""
    if not rows:
        return []
    idx = sorted({round(i * (len(rows) - 1) / max(1, n - 1)) for i in range(n)})
    out = []
    for i in idx:
        iso = rows[i].get("Divedate") or ""
        label = iso
        if len(iso) == 10:  # YYYY-MM-DD -> DD-MM-YY
            y, m, d = iso.split("-")
            label = f"{d}-{m}-{y[2:]}"
        out.append((float(i), label))
    return out


def cmd_count(db: LogBook, a: argparse.Namespace) -> None:
    print(db.count(_filter_from_args(a), predicate=_predicate_from_args(a)))


def cmd_stats(db: LogBook, a: argparse.Namespace) -> None:
    s = db.stats(_filter_from_args(a), predicate=_predicate_from_args(a))
    if a.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return
    _header(f"Stats — {_describe_filters(a)}")
    if s.get("count", 0) == 0:
        print("No dives match.")
        return
    for label, value in _stats_lines(s):
        print(f"{label:<20} {value}")


def _hm(minutes: float) -> str:
    """Minutes -> 'Hh Mm' (e.g. 788 h 41 min)."""
    total = round(minutes)
    return f"{total // 60} h {total % 60:02d} min"


def _stats_lines(s: dict) -> list[tuple[str, str]]:
    """Human-readable (label, value-with-units) pairs, in display order."""
    def num(x, unit, nd=1):
        return f"{x:.{nd}f} {unit}" if x is not None else "—"

    lines = [("Dives", str(s["count"]))]
    if s.get("total_divetime_min") is not None:
        lines.append(("Total dive time",
                      f"{_hm(s['total_divetime_min'])}  ({s['total_divetime_h']:.1f} h)"))
    lines += [
        ("Avg. dive time", num(s.get("avg_divetime_min"), "min")),
        ("Max depth", num(s.get("max_depth_m"), "m")),
        ("Avg. depth", num(s.get("avg_depth_m"), "m")),
        ("Avg. water temp", num(s.get("avg_watertemp_c"), "°C")),
    ]
    return lines


def _group_scope(a: argparse.Namespace, field: str) -> str:
    """Header lead for `group`: 'Top 5 places', 'Bottom 5 places' when a ranked
    list is ascending, 'First 5 places' when sorted by the group value."""
    if not a.limit:
        return field.capitalize()
    if a.sort == "value":
        return f"First {a.limit} {field}"
    lead = "Bottom" if a.desc is False else "Top"
    return f"{lead} {a.limit} {field}"


def cmd_group(db: LogBook, a: argparse.Namespace) -> None:
    if a.agg:
        return _group_agg(db, a)
    if a.sort == "agg":
        sys.exit("error: --sort agg needs --agg FUNC(FIELD)")
    rows = db.group_count(a.by, _filter_from_args(a), limit=a.limit, order=a.sort,
                          desc=a.desc,
                          predicate=_predicate_from_args(a), bin=a.bin)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if a.chart:
        return _group_chart(a, rows, "dives", "dives")
    # virtual split dimensions have no natural plural noun — call them "groups"
    key = a.by.strip().lower()
    field = "groups" if key in ("weekend", "weekday", "night", "day",
                                "watertemp", "temp", "temperature", "temperatura") \
        else _plural(key)
    scope = _group_scope(a, field)
    _header(f"{scope} by number of dives — {_describe_filters(a)}")
    if a.sort == "count":
        # ranked -> number the list
        numbered = [{"#": i, **r} for i, r in enumerate(rows, 1)]
        _print_table(numbered, ["#", "value", "dives"])
    else:
        _print_table(rows, ["value", "dives"])
    total = sum(r["dives"] for r in rows)
    ng = len(rows)
    name = field if ng != 1 else a.by.lower()
    print(f"\n{total} dive{'s' if total != 1 else ''} in {ng} {name}")


def _group_agg(db: LogBook, a: argparse.Namespace) -> None:
    try:
        label, fold, value = query.group_aggregate(a.agg)
    except ValueError as e:
        sys.exit(f"error: --agg: {e}")
    rows = db.group_aggregate(a.by, value, fold, _filter_from_args(a), limit=a.limit,
                              order=a.sort, predicate=_predicate_from_args(a), bin=a.bin,
                              desc=a.desc)
    if a.json:
        print(json.dumps([{"value": r["value"], "dives": r["dives"], label: r["agg"]}
                          for r in rows], ensure_ascii=False, indent=2))
        return
    if a.chart:
        return _group_chart(a, rows, "agg", label)
    key = a.by.strip().lower()
    field = "groups" if key in ("weekend", "weekday", "night", "day",
                                "watertemp", "temp", "temperature", "temperatura") \
        else _plural(key)
    scope = _group_scope(a, field)
    _header(f"{scope} by {label} — {_describe_filters(a)}")
    table = [{"value": r["value"], "dives": r["dives"],
              label: round(r["agg"], 1) if isinstance(r["agg"], float) else r["agg"]}
             for r in rows]
    cols = ["value", "dives", label]
    if a.sort != "value":
        table = [{"#": i, **r} for i, r in enumerate(table, 1)]
        cols = ["#", *cols]
    _print_table(table, cols)
    ng = len(rows)
    print(f"\n{ng} {field if ng != 1 else key}")


_PERIOD_KEYS = {"year": "year", "año": "year", "ano": "year",
                "month": "month", "mes": "month", "week": "week", "semana": "week"}


def _group_chart(a: argparse.Namespace, rows: list[dict], col: str, label: str) -> None:
    """`group --chart`: a line over time for year/month/week groupings (always
    chronological, empty periods filled), horizontal bars for anything else (in
    the table's order)."""
    from .chart import bar_chart, series_chart
    title = f"{label} by {a.by.lower()} — {_describe_filters(a)}"
    period = _PERIOD_KEYS.get(a.by.strip().lower())
    if period is None:
        for line in bar_chart([str(r["value"]) for r in rows], [r[col] for r in rows],
                              title=title):
            print(line)
        return
    vals = {r["value"]: r[col] for r in rows if r["value"] is not None}
    labels = _fill_periods(sorted(vals), period)
    empty = 0 if col == "dives" else None   # no dives = 0; no data to fold = gap
    ys: list[float | None] = [vals.get(lbl, empty) for lbl in labels]
    present = [y for y in ys if y is not None]
    if not present:
        print("(no data to plot)")
        return
    step = max(1, len(labels) // 8)
    xticks = [(float(i), labels[i]) for i in range(0, len(labels), step)]
    int_y = all(float(y).is_integer() for y in present)
    for line in series_chart(list(range(len(labels))), ys, title=title, ylabel=label,
                             xticks=xticks, int_y=int_y, gaps=True):
        print(line)


def cmd_years(db: LogBook, a: argparse.Namespace) -> None:
    rows = db.dives_per_year(_filter_from_args(a), predicate=_predicate_from_args(a))
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    _print_table(rows, ["year", "n"])


def cmd_tanks(db: LogBook, a: argparse.Namespace) -> None:
    sizes = db.tank_sizes()
    if a.json:
        print(json.dumps(sizes))
        return
    print(" ".join(_fmt(s) for s in sizes))


def cmd_tags(db: LogBook, a: argparse.Namespace) -> None:
    rows = db.tags(_filter_from_args(a), predicate=_predicate_from_args(a))
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    _print_table([{"tag": "#" + r["tag"], "dives": r["dives"]} for r in rows],
                 ["tag", "dives"])


def cmd_divers(db: LogBook, a: argparse.Namespace) -> None:
    rows = db.divers()
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    for r in rows:
        mark = " *" if r["owner"] else ""
        print(f"{r['id']:>3}  {r['dives']:>4}  {r['name']}{mark}")
    print("\n* = owner (used by default)")


def _iter_subparsers(parser: argparse.ArgumentParser) -> dict:
    for act in parser._actions:
        if isinstance(act, argparse._SubParsersAction):
            return act.choices
    return {}


def _option_strings(p: argparse.ArgumentParser) -> list[str]:
    out: list[str] = []
    for act in p._actions:
        out.extend(act.option_strings)
    return out


def _bash_completion_script() -> str:
    """Generate a static bash completion from the live argparse parser, so it
    always matches the current commands and options."""
    parser = build_parser()
    subs = _iter_subparsers(parser)
    names = " ".join(subs)
    global_opts = " ".join(_option_strings(parser))
    # value suggestions for positionals that take a known set of words
    from .db import _GROUPABLE
    positional = {
        "group": [*sorted(_GROUPABLE), "year", "month", "week", "weekend",
                  "night", "buddy", "region", "watertemp"],
        "graph": [*sorted(GRAPH_FIELDS), "count"],
        "info": ["last", "first"],
        "profile": ["last", "first"],
        "completion": ["bash"],
    }
    cases = []
    for name, sp in subs.items():
        words = _option_strings(sp) + positional.get(name, [])
        cases.append(f"    {name}) opts=\"{' '.join(words)}\" ;;")
    cases_block = "\n".join(cases)
    return f"""\
# bash completion for pandive-cli / pdive — generated by `pdive completion bash`.
# Regenerate after changing the CLI; it is derived from the argparse parser.
_pandive_cli() {{
    local cur cmd i
    COMPREPLY=()
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    local global="{global_opts}"
    cmd=""
    for ((i=1; i<COMP_CWORD; i++)); do
        case "${{COMP_WORDS[i]}}" in
            -*) ;;
            *) cmd="${{COMP_WORDS[i]}}"; break ;;
        esac
    done
    if [[ -z "$cmd" ]]; then
        COMPREPLY=( $(compgen -W "{names} $global" -- "$cur") )
        return
    fi
    local opts=""
    case "$cmd" in
{cases_block}
    esac
    COMPREPLY=( $(compgen -W "$opts $global" -- "$cur") )
}}
complete -o default -F _pandive_cli pandive-cli pdive
"""


def cmd_completion(db: None, a: argparse.Namespace) -> None:
    print(_bash_completion_script(), end="")


def cmd_query_help(db: None, a: argparse.Namespace) -> None:
    print(query.help_text())


def cmd_pull(db: None, a: argparse.Namespace) -> None:
    # imported lazily so the rest of the CLI works without google-auth installed
    from .gdrive import GDriveConfig, download
    cfg = GDriveConfig.from_env(key_file=a.key, folder_id=a.folder, file_name=a.name)
    out = a.out or getenv("DB") or DEFAULT_DB_NAME
    meta = download(cfg, out)
    size = f"{meta['bytes']:,} bytes"
    if meta["downloaded_bytes"] != meta["bytes"]:
        size = f"{meta['downloaded_bytes']:,} bytes, {size} decompressed"
    print(f"downloaded {meta['name']} ({size}) -> {meta['path']}")
    print(f"  modified on Drive: {meta.get('modifiedTime', '?')}")


def _positive_minutes(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = 0.0
    if not 0 < value < float("inf"):
        raise argparse.ArgumentTypeError(f"{text!r} is not a positive number of minutes")
    return value


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pandive-cli",
                                description="Query a PanDive / DiveMate .ddb logbook.")
    p.add_argument("--db", default=DEFAULT_DB, help=f"path to .ddb (default: {DEFAULT_DB})")
    p.add_argument("--json", action="store_true", help="output JSON")
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("list", help="list dives matching a query "
                        "(sort/limit go in the query, e.g. '... sort depth desc limit 10')")
    _add_filter_args(pl)
    pl.add_argument("--columns", help="comma-separated column list")
    pl.set_defaults(func=cmd_list)

    pi = sub.add_parser("info", help="show every detail of one dive by its number")
    pi.add_argument("number", metavar="N",
                    help="dive number (e.g. 501), or 'last' / 'first'")
    pi.add_argument("--diver", type=int, metavar="ID",
                    help="pick a diver if a number is shared (default: the owner)")
    pi.add_argument("--all-divers", action="store_true",
                    help="search every diver profile")
    pi.add_argument("--include-deleted", action="store_true",
                    help="include dives DiveMate soft-deleted (Status=2)")
    pi.set_defaults(func=cmd_info)

    ppr = sub.add_parser("profile", help="table of depth and temperature over a dive")
    ppr.add_argument("number", metavar="N",
                     help="dive number (e.g. 501), or 'last' / 'first'")
    ppr.add_argument("--every", type=_positive_minutes, metavar="MIN",
                     help="one row every MIN minutes (default: every sample)")
    ppr.add_argument("--columns", metavar="LIST",
                     help="comma-separated columns to show, in order: "
                     f"{', '.join(PROFILE_COLUMNS)} "
                     f"(default: {','.join(DEFAULT_PROFILE_COLUMNS)})")
    ppr.add_argument("--add-column", action="append", metavar="NAME",
                     help="append an empty column to fill in by hand (repeatable)")
    pfmt = ppr.add_mutually_exclusive_group()
    pfmt.add_argument("--csv", dest="format", action="store_const", const="csv",
                      help="output CSV")
    pfmt.add_argument("--markdown", "--md", dest="format", action="store_const",
                      const="markdown", help="output a Markdown table")
    pfmt.add_argument("--chart", metavar="FIELD[,FIELD]",
                      help="draw one or two fields over the dive instead of a table: "
                      f"{', '.join(PROFILE_CHART_LABELS)} (e.g. ndl,tts)")
    ppr.add_argument("--diver", type=int, metavar="ID",
                     help="pick a diver if a number is shared (default: the owner)")
    ppr.add_argument("--include-deleted", action="store_true",
                     help="include dives DiveMate soft-deleted (Status=2)")
    ppr.set_defaults(func=cmd_profile, all_divers=False)

    pc = sub.add_parser("count", help="count matching dives")
    _add_filter_args(pc)
    pc.set_defaults(func=cmd_count)

    pgr = sub.add_parser("graph", help="plot a numeric field over time (+ filters)")
    pgr.add_argument("field", help="field to plot: depth (maxdepth), avgdepth, "
                     "divetime, watertemp, sac; or 'count' for dives per period")
    pgr.add_argument("--by", choices=("week", "month", "year"),
                     help="for 'count': bucket size (default month)")
    pgr.add_argument("--desc", action="store_true", help="newest first")
    _add_filter_args(pgr)
    pgr.set_defaults(func=cmd_graph)

    ps = sub.add_parser("stats", help="aggregate stats over matching dives")
    _add_filter_args(ps)
    ps.set_defaults(func=cmd_stats)

    pg = sub.add_parser("group", help="count dives grouped by a field (+ filters)")
    pg.add_argument("by", help="field to group by: Place, Country, Region, Buddy, "
                    "Computer, Divesuit, Water, Tanksize, Boat, Rating, ... or year / "
                    "month / week / weekend / night / watertemp")
    pg.add_argument("--limit", type=int, help="show only the top N groups")
    pg.add_argument("--agg", metavar="FUNC(FIELD)",
                    help="also fold a per-dive query field over each group: "
                    "avg/sum/min/max/count, e.g. avg(gasleft) or max(sum(endbar))")
    pg.add_argument("--sort", choices=("count", "value", "agg"), default="count",
                    help="order by dive count (default), by the group value, or by "
                    "the --agg result (largest first)")
    pdir = pg.add_mutually_exclusive_group()
    pdir.add_argument("--asc", dest="desc", action="store_false", default=None,
                      help="sort ascending (default for --sort value)")
    pdir.add_argument("--desc", dest="desc", action="store_true",
                      help="sort descending (default for --sort count / agg)")
    pg.add_argument("--bin", type=int, default=2,
                    help="band width in °C for 'watertemp' grouping (default 2)")
    pg.add_argument("--chart", action="store_true",
                    help="draw the result instead of a table: a line over time for "
                    "year/month/week, horizontal bars otherwise")
    _add_filter_args(pg)
    pg.set_defaults(func=cmd_group)

    py = sub.add_parser("years", help="dive count per year")
    _add_filter_args(py)
    py.set_defaults(func=cmd_years)

    pt = sub.add_parser("tanks", help="list distinct tank sizes")
    pt.set_defaults(func=cmd_tanks)

    ptag = sub.add_parser("tags",
                          help="list tags (comment #tags + structured), with counts")
    _add_filter_args(ptag)
    ptag.set_defaults(func=cmd_tags)

    pd = sub.add_parser("divers", help="list diver profiles and dive counts")
    pd.set_defaults(func=cmd_divers)

    pqh = sub.add_parser("query-help", aliases=["qhelp"],
                         help="explain the query language (fields, operators, examples)")
    pqh.set_defaults(func=cmd_query_help, no_db=True)

    pcomp = sub.add_parser("completion",
                           help="print a bash completion script for pandive-cli / pdive")
    pcomp.add_argument("shell", nargs="?", choices=["bash"], default="bash")
    pcomp.set_defaults(func=cmd_completion, no_db=True)

    pp = sub.add_parser("pull", help="download the logbook from Google Drive")
    pp.add_argument("--key", help="service-account JSON key (env PANDIVE_GDRIVE_KEY)")
    pp.add_argument("--folder", help="Drive folder ID (env PANDIVE_GDRIVE_FOLDER)")
    pp.add_argument("--name", help="file name in the folder (default PanDive-latest.ddb, "
                    "then DiveMate.ddb); NAME.gz is preferred and decompressed")
    pp.add_argument("--out", help=f"where to save it (default $PANDIVE_DB or {DEFAULT_DB_NAME})")
    pp.set_defaults(func=cmd_pull, no_db=True)

    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    try:
        if getattr(a, "no_db", False):
            # commands like 'pull' don't need (or may create) the DB
            a.func(None, a)
        else:
            with LogBook(a.db) as db:
                a.func(db, a)
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except (ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

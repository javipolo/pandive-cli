# PROJECT_MAP

Architectural index of `pandive-cli` (formerly `divemate-cli`). Read this first
to locate logic before scanning the tree.

## 1. Overview & stack

Query/stats CLI over a PanDive / DiveMate `.ddb` (SQLite) dive logbook. Reads
the DB read-only, filters/aggregates dives, prints tables, stats and coloured
terminal charts. Also reads the Pandive extension tables (see memory
`pandive-extension-schema`).

- Python `>=3.10`, packaged with setuptools (`pyproject.toml`).
- Runtime deps: `lark>=1.2` (grammar for the `--query` language),
  `plotext>=5.2,<6` (terminal charts, pinned to 5.x API).
- Optional: `gdrive` extra (`google-auth`, `requests`) for `pull`; `dev` extra
  (`pytest`).
- Lint: `ruff` (config in `pyproject.toml`, line-length 100).

## 2. Entry points & execution

- CLI entry: `pandive-cli` and `pdive` = `pandive.cli:main` (console scripts) /
  `python -m pandive.cli`.
- `pandive-cli` (repo root) + `pdive` symlink: shell wrapper that sources
  `~/.config/pandive-cli/config` (fallback `~/.config/divemate-cli/config`)
  and runs the CLI (via container image or local).
- Subcommands: `list info profile count graph stats group years tanks tags divers
  query-help completion pull`.
- Make targets: `make test` (pytest), `make lint` (ruff), `make completion`
  (regenerate `completions/pandive-cli.bash`), `make hooks` (enable `.githooks`),
  `make build/install/config/clean` (container + install).
- Tests: `tests/` via `python -m pytest`.

## 3. Module & directory map

```
pandive/         Python package (all app logic)
completions/     generated bash completion (pandive-cli.bash) — do not hand-edit
tests/           pytest suite
.githooks/       pre-commit (completion+test), prepare-commit-msg, pre-push
Containerfile    container build; the pandive-cli wrapper runs this image
Makefile         dev/build tasks
config.example   sample config sourced by the pandive-cli wrapper
```

Package `pandive/` (all `.py` relevant):

- `__init__.py` — package marker / library docstring. No logic.
- `db.py` — **data-access layer, no printing.** `class LogBook` (open/query the
  SQLite DB) with `dives`, `dive_full`, `dive_profile`, `count`, `stats`,
  `group_count`, `group_buddies`, `group_aggregate` (group + fold a per-dive
  value, for `group --agg`), `dives_per_year`, `tags`, `boundary_number`,
  `divers`, `tank_sizes`, cached helpers `buddy_names` / `dive_tags` /
  `dive_tanks` (per-dive tank rows; redundant blanks per `is_blank_tank`
  dropped) / `sac` /
  `owner_id`. `@dataclass DiveFilter` (structured filter).
  `sample_profile()` (pure: thin a `dive_profile` result to one row every N
  minutes, for `profile --every`); `_parse_deco()` (NDL/TTS/stop from `Profile4`). Module consts:
  `DIVE_COLUMNS`, `_GROUPABLE`, `TEMP_BIN_C`, `EMPTY_SENTINEL`, night-window
  consts. `_group_expr` maps a group key (incl. virtual year/month/week/
  weekend/night/watertemp) to SQL.
- `cli.py` — **argparse frontend + presentation.** `build_parser()`, `main()`,
  one `cmd_*` per subcommand, table/row formatting (`_print_table`, `_fmt_cell`,
  `_print_dive`), arg→filter glue (`_filter_from_args`, `_predicate_from_args`,
  `_query_text`/`_regroup` that reassemble shell-split query tokens), bash
  completion generator (`_bash_completion_script`).
- `query.py` — **`--query` filter language** (lark LALR grammar `_GRAMMAR`).
  AST nodes (`And/Or/Not/Compare/Flag/Query`), `FieldSpec` registry `_SPECS` +
  `_ALIASES`, field getters (`_tags` merges comment `#tags` + `db_tags`,
  `_buddies`, `_water`, `_is_night`, per-tank `_gases`/`_o2s`/`_tank_values`…),
  `gas_name()` (Air/EAN32/O2/Tx21/35), aggregates `sum/min/max/avg/count(field)`
  over multi-valued fields resolved as virtual NUMBER fields by `_resolve`
  (`_AGG_FUNCS`, `is_aggregate`, `resolve_field`), `group_aggregate()` (parses
  `group --agg` specs such as `avg(gasleft)`), `parse()`, `predicate()`, `sort_key()`,
  typed comparison (`_cmp_text/number/date/bool`), `help_text()`.
- `dates.py` — **pure date/period helpers**, no DB. `parse_date` (ISO + ES
  `dd-mm-yyyy`), `format_date_es`, `parse_period` ("this month", "2024",
  "last year"…) → ISO range.
- `chart.py` — **terminal charts via plotext.** `series_chart`, `bar_chart`
  (horizontal bars, for `group --chart`), `samples_chart` (one or two per-sample
  fields on twin axes, for `profile --chart`), `profile_chart`
  (depth/temp dive profile), `term_width`, tick helpers.
- `env.py` — **settings**: `getenv(name)` reads `PANDIVE_<name>`, falling back to
  legacy `DIVEMATE_<name>`; `default_db()`; `DEFAULT_DB_NAME` (`PanDive.ddb`),
  `LEGACY_DB_NAME` (`DiveMate.ddb`).
- `gdrive.py` — **`pull` backend**: download the `.ddb` from a Google Drive
  folder with a service account. `GDriveConfig`, `find_file`, `download`.
  Without a configured name it tries `DEFAULT_REMOTE_NAMES`
  (`PanDive-latest.ddb`, then `DiveMate.ddb`); for each it prefers the
  gzip-compressed `<name>.gz` (decompressed on download), falling back to the
  plain `<name>`.
  Imported lazily (optional `gdrive` extra).

## 4. Data flow & architecture

```
argv → cli.build_parser → cmd_* (cli.py)
         ↓ build filter
   DiveFilter (structured)  +  query.predicate(text)  ← lark grammar (query.py)
         ↓
   LogBook (db.py): SQL WHERE from DiveFilter → fetch rows → enrich
     (buddy_names, tanks/tank_sizes, dive_tags) → apply query predicate in Python
         ↓ plain dict rows
   cli.py formatting (_print_table / _print_dive / _stats_lines)
     or chart.py (series/profile) → stdout
```

- Two-stage filtering: `DiveFilter` becomes SQL (cheap, in DB); the `--query`
  predicate runs in Python over enriched row dicts (expressive: tags, buddies,
  night/weekend, computed SAC).
- `db.py` never prints; `cli.py`/`chart.py` own all output. `dates.py` and
  `query.py` are pure (no DB). `gdrive.py` is the only network module.
- Pandive extension tables are optional: `LogBook._has_table` guards access so a
  plain DiveMate DB still works.

## 4b. Pandive DB extension schema

Pandive = a separate (user-built) divelog tool compatible with the DiveMate
`.ddb` schema but extended with extra `Pandive*` tables. A plain DiveMate DB lacks
them — `LogBook._has_table` guards all access. Sample DB: `pandive.ddb` (set via
`PANDIVE_DB` / legacy `DIVEMATE_DB` in the config).

Extra tables: `PandiveTag`, `PandiveDiveTag`, `PandiveSiteTag`, `PandiveDiveType`,
`PandiveDiveTypeTank`, `PandiveGas`, `PandiveComputer`, `PandiveTankPreset`,
`PandiveSampleExtra`, `PandiveSync`, `PandivePending`.

Structured tags (vs DiveMate's comment `#hashtags`):

- `PandiveTag(Id INTEGER PK, Name TEXT)` — tag dictionary.
- `PandiveDiveTag(DiveId, TagId, PK(DiveId,TagId))` — link table.
  `DiveId` = `Logbook.ID` (**not** `Logbook.Number`).
- `PandiveSiteTag(PlaceId, TagId, PK(PlaceId,TagId))` — tags on a dive **site**.
  `PlaceId` = `Place.ID` = `Logbook.PlaceID`. Every dive at that site **inherits**
  the tag. `LogBook.dive_tags()` merges direct (`PandiveDiveTag`) + inherited
  (`PandiveSiteTag` resolved through `Logbook.PlaceID`) into one `Logbook.ID ->
  names` map, direct first, de-duplicated case-insensitively.

The `tag=` filter and `tags` listing read both sources: comment `#tags` and these
structured tags (merged via the `db_tags` row key in `db.py`/`query.py`). `info`
shows a dive's combined tags via `LogBook._combined_tags` (exposed as the `tags`
row key on `dive_full`, rendered by the `__tags__` section in `_print_dive`).
Inherited site tags flow through all of these transparently (dive 731 in the
sample DB has one direct tag and one inherited from its site).

## 5. Project conventions

- **Layering:** data layer (`db.py`) frontend-agnostic and silent; presentation
  only in `cli.py`/`chart.py`; pure helpers isolated (`dates.py`, `query.py`).
- **Typing:** type hints throughout; `from __future__`-style `X | None` unions
  (py≥3.10); `@dataclass` for `DiveFilter`/`GDriveConfig`/AST nodes.
- **Config/env:** settings are `PANDIVE_*`, read via `env.getenv` with the legacy
  `DIVEMATE_*` name as fallback (the wrapper does the same). `PANDIVE_DB`
  (default `./PanDive.ddb`, or `./DiveMate.ddb` if only that exists);
  `pandive-cli` wrapper sources `~/.config/pandive-cli/config` (fallback
  `~/.config/divemate-cli/config`); Google Drive via `PANDIVE_GDRIVE_*`.
- **DB access:** read-only SQLite via `sqlite3` with `row_factory = Row`; sentinel
  `-300.0` for empty temps normalised to `None`; expensive maps cached on the
  instance (`_buddies`, `_sac`, `_dive_tags`).
- **Errors:** `ValueError` for bad user input (unknown group field, bad query),
  surfaced by `cli.main`.
- **Generated artefacts:** `completions/pandive-cli.bash` is generated from the parser —
  run `make completion` (or the git hook) after CLI changes; never hand-edit.
- **Tests:** pytest in `tests/`; `test_query.py` exercises the pure parser/
  evaluator against a representative record dict (no DB); `test_cli_query.py`
  covers CLI token reassembly; `test_env.py` the `PANDIVE_*`/`DIVEMATE_*` fallback
  and default file names.
- **Workflow:** commit per feature straight to `main`; always commit after changes; push only when asked.

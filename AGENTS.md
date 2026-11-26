# pandive-cli — notes for Claude

Query/stats CLI for a PanDive / DiveMate `.ddb` (SQLite) logbook (the project
was formerly `divemate-cli`; commands are `pandive-cli` and the alias `pdive`).
`db.py` is the frontend-agnostic data layer (no printing); `cli.py` is the
argparse frontend; `dates.py` holds pure date/period helpers; `env.py` reads the
`PANDIVE_*` settings; `chart.py` renders terminal charts.

## Workflow

- **Work directly on `main`.** No feature branches — commit straight to `main`.
- **Commit per feature.** One logical change per commit — don't batch several
  unrelated features into one commit. Commit as each feature is finished, before
  starting the next.
- **Always commit after making changes.** When a change is done, commit it
  without waiting to be asked; never leave work uncommitted. Push only when asked.
- **No `Co-Authored-By` trailers.** Never add `Co-Authored-By:` lines (or any
  other AI attribution) to commit messages.
- `completions/pandive-cli.bash` is generated from the CLI parser. `make hooks`
  installs a pre-commit hook that regenerates it when `pandive/cli.py` changes;
  otherwise run `make completion` after CLI changes.

## Mantenimiento del Mapa del Proyecto

- `PROJECT_MAP.md` (raíz) es el índice arquitectónico del proyecto. **Al iniciar
  cualquier tarea de exploración o planificación, léelo primero** antes de buscar
  archivos manualmente.
- Cada vez que crees, elimines o renombres un módulo, o alteres de forma
  significativa la responsabilidad o la interfaz pública de un archivo existente,
  **actualiza `PROJECT_MAP.md` como paso final de la tarea**, sin esperar a que se
  te pida.

## Sample database

A sample `.ddb` for manual testing is pointed to by `PANDIVE_DB` (or the legacy
`DIVEMATE_DB`) in `~/.config/pandive-cli/config`, falling back to
`~/.config/divemate-cli/config`. Source that file and export the variable to run
the CLI against it.

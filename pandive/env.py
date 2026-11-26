"""Environment settings, with the legacy ``DIVEMATE_*`` names as a fallback.

Every setting is read from ``PANDIVE_<NAME>`` first; setups from before the
rename to pandive-cli still work through ``DIVEMATE_<NAME>``.
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_DB_NAME = "PanDive.ddb"
LEGACY_DB_NAME = "DiveMate.ddb"


def getenv(name: str) -> str | None:
    """Value of ``PANDIVE_<name>``, falling back to the legacy ``DIVEMATE_<name>``."""
    return os.environ.get(f"PANDIVE_{name}") or os.environ.get(f"DIVEMATE_{name}") or None


def default_db() -> str:
    """The logbook to open when ``--db`` isn't given.

    ``$PANDIVE_DB`` if set, else ``./PanDive.ddb``; ``./DiveMate.ddb`` is used
    only when it exists and ``./PanDive.ddb`` doesn't.
    """
    env = getenv("DB")
    if env:
        return env
    if not Path(DEFAULT_DB_NAME).exists() and Path(LEGACY_DB_NAME).exists():
        return LEGACY_DB_NAME
    return DEFAULT_DB_NAME

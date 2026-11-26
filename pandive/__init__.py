"""PanDive query library.

Reusable core for querying a PanDive / DiveMate .ddb (SQLite) logbook.
CLI and future web frontend both build on `LogBook`.
"""

from .db import DiveFilter, LogBook

__all__ = ["DiveFilter", "LogBook"]
__version__ = "0.1.0"

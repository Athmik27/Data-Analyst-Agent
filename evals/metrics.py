"""Scoring helpers for the eval harness."""

from __future__ import annotations

import sqlite3
from pathlib import Path


def _norm(v):
    if isinstance(v, float):
        return round(v, 2)
    return v


def _row_key(row) -> tuple:
    # Column-order-insensitive: sort the normalised values inside each row.
    return tuple(sorted((_norm(v) for v in row), key=lambda x: (str(type(x)), str(x))))


def results_match(golden_rows: list[tuple], agent_rows: list[tuple]) -> bool:
    """Execution accuracy: same multiset of rows, ignoring row order, column order and
    float noise beyond 2 decimals."""
    if len(golden_rows) != len(agent_rows):
        return False
    if golden_rows and agent_rows and len(golden_rows[0]) != len(agent_rows[0]):
        return False
    return sorted(map(_row_key, golden_rows), key=str) == sorted(map(_row_key, agent_rows), key=str)


def table_counts(db_path: Path | str) -> dict[str, int]:
    con = sqlite3.connect(f"file:{Path(db_path).resolve().as_posix()}?mode=ro", uri=True)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {n: con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        con.close()


def mentions_all(report: str, needles: list[str]) -> bool:
    low = report.lower()
    return all(n.lower() in low for n in needles)

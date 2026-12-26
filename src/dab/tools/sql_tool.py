"""Guarded, read-only SQL execution.

Four independent layers (any one of them is enough to stop a write):
  1. Static validation: single SELECT/WITH statement, forbidden keywords rejected.
  2. Read-only connection (SQLite URI mode=ro).
  3. SQLite authorizer: only SELECT/READ/FUNCTION/RECURSIVE actions are permitted. Writes, DDL,
     PRAGMA, ATTACH, load_extension and reads of sqlite_* internal tables are denied.
  4. Resource limits: wall-clock timeout (progress handler) and a row cap.
"""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ..errors import SQLExecutionError, SQLRejected
from .schema import connect_ro

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|reindex|truncate|"
    r"load_extension|begin|commit|rollback|savepoint|grant|revoke)\b",
    re.IGNORECASE,
)
_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_STRING = re.compile(r"'(?:[^']|'')*'")

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}
_ALLOWED_ACTIONS.add(getattr(sqlite3, "SQLITE_RECURSIVE", 33))  # recursive CTEs; constant not always exposed


@dataclass
class SQLResult:
    sql: str
    columns: list[str]
    rows: list[tuple]
    truncated: bool = False
    elapsed_s: float = 0.0
    meta: dict = field(default_factory=dict)

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def to_dataframe(self) -> pd.DataFrame:
        return pd.DataFrame(self.rows, columns=self.columns)

    def to_text(self, max_rows: int = 40) -> str:
        def fmt(v):
            if isinstance(v, float):
                return f"{v:,.2f}" if abs(v) >= 1000 else f"{v:.4g}" if abs(v) < 1 else f"{v:.2f}"
            return str(v)

        lines = [" | ".join(self.columns), " | ".join("---" for _ in self.columns)]
        for row in self.rows[:max_rows]:
            lines.append(" | ".join(fmt(v) for v in row))
        if self.row_count > max_rows or self.truncated:
            lines.append(f"... ({self.row_count} rows{'+' if self.truncated else ''} total, showing {max_rows})")
        return "\n".join(lines)


def clean_sql(sql: str) -> str:
    """Strip markdown fences, comments and a trailing semicolon."""
    sql = sql.strip()
    sql = re.sub(r"^```(?:sql)?\s*|\s*```$", "", sql, flags=re.IGNORECASE).strip()
    sql = _COMMENT.sub(" ", sql).strip()
    return sql.rstrip(";").strip()


def validate_sql(sql: str) -> str:
    """Return the cleaned SQL or raise SQLRejected."""
    cleaned = clean_sql(sql)
    if not cleaned:
        raise SQLRejected("Empty SQL.")
    no_strings = _STRING.sub("''", cleaned)
    if ";" in no_strings:
        raise SQLRejected("Only a single SQL statement is allowed.")
    if not re.match(r"^(select|with)\b", no_strings, re.IGNORECASE):
        raise SQLRejected("Only SELECT queries (optionally starting with WITH) are allowed.")
    bad = _FORBIDDEN.search(no_strings)
    if bad:
        raise SQLRejected(f"Forbidden keyword in SQL: {bad.group(0).upper()}")
    return cleaned


class SQLTool:
    def __init__(self, db_path: Path | str, timeout_s: float = 5.0, max_rows: int = 1000):
        self.db_path = Path(db_path)
        self.timeout_s = timeout_s
        self.max_rows = max_rows

    def _authorizer(self):
        def authorize(action, arg1, arg2, dbname, source):
            if action not in _ALLOWED_ACTIONS:  # writes, DDL, PRAGMA, ATTACH, transactions...
                return sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_READ and (arg1 or "").lower().startswith("sqlite_"):
                return sqlite3.SQLITE_DENY  # sqlite_master and other internal tables
            if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() == "load_extension":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        return authorize

    def run(self, sql: str) -> SQLResult:
        cleaned = validate_sql(sql)
        con = connect_ro(self.db_path)
        deadline = time.perf_counter() + self.timeout_s
        con.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 10_000)
        con.set_authorizer(self._authorizer())
        t0 = time.perf_counter()
        try:
            cur = con.execute(cleaned)
            columns = [d[0] for d in cur.description or []]
            rows = cur.fetchmany(self.max_rows + 1)
        except sqlite3.DatabaseError as e:
            msg = str(e)
            if "not authorized" in msg.lower():
                raise SQLRejected(f"Query touches something that is not allowed: {msg}") from e
            if "interrupted" in msg.lower():
                raise SQLExecutionError(f"Query exceeded the {self.timeout_s}s time limit.") from e
            raise SQLExecutionError(msg) from e
        finally:
            con.close()
        truncated = len(rows) > self.max_rows
        return SQLResult(
            sql=cleaned,
            columns=columns,
            rows=[tuple(r) for r in rows[: self.max_rows]],
            truncated=truncated,
            elapsed_s=time.perf_counter() - t0,
        )

"""Schema introspection. Produces the text the model sees and the table allow-list."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def connect_ro(db_path: Path | str) -> sqlite3.Connection:
    """Open a read-only connection (SQLite enforces it at the file level)."""
    uri = f"file:{Path(db_path).resolve().as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True)


def list_tables(db_path: Path | str) -> list[str]:
    con = connect_ro(db_path)
    try:
        rows = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    finally:
        con.close()
    return [r[0] for r in rows]


def describe_table(con: sqlite3.Connection, table: str, max_categories: int = 12) -> dict:
    if not _IDENT.match(table):
        raise ValueError(f"Unsafe table name: {table!r}")
    cols = con.execute(f'PRAGMA table_info("{table}")').fetchall()
    n_rows = con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    columns = []
    for _cid, name, ctype, notnull, _default, pk in cols:
        info = {"name": name, "type": ctype or "TEXT", "pk": bool(pk)}
        if ctype in ("TEXT", "") and n_rows:
            distinct = con.execute(f'SELECT COUNT(DISTINCT "{name}") FROM "{table}"').fetchone()[0]
            if distinct <= max_categories:
                vals = [r[0] for r in con.execute(f'SELECT DISTINCT "{name}" FROM "{table}" ORDER BY 1')]
                info["values"] = vals
            elif "date" in name.lower():
                lo, hi = con.execute(f'SELECT MIN("{name}"), MAX("{name}") FROM "{table}"').fetchone()
                info["range"] = (lo, hi)
        columns.append(info)
    fks = [(r[3], r[2], r[4]) for r in con.execute(f'PRAGMA foreign_key_list("{table}")').fetchall()]
    return {"table": table, "rows": n_rows, "columns": columns, "foreign_keys": fks}


def table_text(desc: dict) -> str:
    lines = [f"TABLE {desc['table']} ({desc['rows']} rows)"]
    for c in desc["columns"]:
        extra = ""
        if "values" in c:
            extra = " values=" + ", ".join(map(str, c["values"]))
        elif "range" in c:
            extra = f" range={c['range'][0]}..{c['range'][1]}"
        pk = " PRIMARY KEY" if c["pk"] else ""
        lines.append(f"  - {c['name']} {c['type']}{pk}{extra}")
    for col, ref_table, ref_col in desc["foreign_keys"]:
        lines.append(f"  - FOREIGN KEY {col} -> {ref_table}.{ref_col}")
    return "\n".join(lines)


def describe_database(db_path: Path | str) -> list[dict]:
    con = connect_ro(db_path)
    try:
        tables = [
            r[0]
            for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return [describe_table(con, t) for t in tables]
    finally:
        con.close()


def schema_text(db_path: Path | str) -> str:
    return "\n\n".join(table_text(d) for d in describe_database(db_path))

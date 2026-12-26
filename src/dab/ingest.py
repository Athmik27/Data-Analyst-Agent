"""CSV -> SQLite ingestion (the only code path that writes to the database).

The agent itself never writes: it opens the file read-only. Uploads go through this module,
which sanitises identifiers so a hostile CSV header cannot smuggle SQL into a table definition.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import IO

import pandas as pd

from .errors import DabError

MAX_ROWS = 500_000
MAX_COLUMNS = 200


def sanitize_identifier(name: str, prefix: str = "t_") -> str:
    ident = re.sub(r"[^A-Za-z0-9_]+", "_", str(name).strip()).strip("_").lower()
    if not ident:
        ident = "col"
    if ident[0].isdigit():
        ident = prefix + ident
    if ident.startswith("sqlite_"):
        ident = prefix + ident
    return ident[:63]


def _unique(names: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for n in names:
        if n in seen:
            seen[n] += 1
            out.append(f"{n}_{seen[n]}")
        else:
            seen[n] = 0
            out.append(n)
    return out


def ingest_csv(
    db_path: Path | str,
    source: str | Path | IO,
    table: str,
    *,
    replace: bool = False,
    max_rows: int = MAX_ROWS,
) -> dict:
    table = sanitize_identifier(table)
    try:
        df = pd.read_csv(source, nrows=max_rows + 1)
    except Exception as e:
        raise DabError(f"Could not read the CSV: {e}") from e
    if len(df) > max_rows:
        raise DabError(f"CSV has more than {max_rows:,} rows.")
    if df.empty or len(df.columns) == 0:
        raise DabError("CSV is empty.")
    if len(df.columns) > MAX_COLUMNS:
        raise DabError(f"CSV has more than {MAX_COLUMNS} columns.")
    df.columns = _unique([sanitize_identifier(c, prefix="c_") for c in df.columns])
    for col in df.columns:  # ISO-format anything that parses as a date so SQLite date functions work
        if "date" in col and not pd.api.types.is_numeric_dtype(df[col]):
            parsed = pd.to_datetime(df[col], errors="coerce")
            if parsed.notna().mean() > 0.9:
                df[col] = parsed.dt.strftime("%Y-%m-%d")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        df.to_sql(table, con, if_exists="replace" if replace else "fail", index=False)
        con.commit()
    except ValueError as e:  # table exists and replace=False
        raise DabError(f"Table {table!r} already exists (pass replace=true to overwrite).") from e
    finally:
        con.close()
    return {"table": table, "rows": len(df), "columns": list(df.columns)}

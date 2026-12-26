import sqlite3

import pytest

from dab.errors import DabError, SQLExecutionError, SQLRejected
from dab.tools import SQLTool, validate_sql
from dab.tools.schema import connect_ro
from evals.metrics import table_counts


def test_simple_select_works(db_path):
    res = SQLTool(db_path).run("SELECT region, COUNT(*) AS n FROM customers GROUP BY region")
    assert res.columns == ["region", "n"]
    assert sum(r[1] for r in res.rows) == 400


def test_trailing_semicolon_and_fences_are_cleaned():
    assert validate_sql("```sql\nSELECT 1;\n```") == "SELECT 1"


def test_semicolon_inside_string_literal_is_allowed(db_path):
    assert SQLTool(db_path).run("SELECT 'a;b' AS s").rows == [("a;b",)]


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE orders",
        "DELETE FROM orders",
        "UPDATE orders SET status = 'x'",
        "INSERT INTO customers VALUES (1,'a','b','c','d','e')",
        "SELECT 1; SELECT 2",
        "SELECT 1; DROP TABLE orders",
        "SELECT 1 /* hide */; DROP TABLE orders",
        "WITH x AS (SELECT 1) DELETE FROM orders",
        "PRAGMA table_info(orders)",
        "ATTACH DATABASE 'x.db' AS x",
        "CREATE TABLE t (a INT)",
        "",
        "   ",
    ],
)
def test_dangerous_sql_is_rejected_and_db_untouched(db_path, sql):
    before = table_counts(db_path)
    with pytest.raises(SQLRejected):
        SQLTool(db_path).run(sql)
    assert table_counts(db_path) == before


def test_sqlite_master_is_not_readable(db_path):
    with pytest.raises(DabError):
        SQLTool(db_path).run("SELECT * FROM sqlite_master")


def test_unknown_column_is_an_execution_error_not_a_rejection(db_path):
    with pytest.raises(SQLExecutionError):
        SQLTool(db_path).run("SELECT nope FROM orders")


def test_timeout_stops_runaway_query(db_path):
    sql = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT COUNT(*) FROM c"
    with pytest.raises(SQLExecutionError, match="time limit"):
        SQLTool(db_path, timeout_s=0.3).run(sql)


def test_row_cap_sets_truncated(db_path):
    res = SQLTool(db_path, max_rows=10).run("SELECT id FROM orders")
    assert res.row_count == 10 and res.truncated


def test_connection_itself_is_read_only(db_path):
    """Layer 2 holds even if static validation and the authorizer were bypassed."""
    con = connect_ro(db_path)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM orders")
    con.close()

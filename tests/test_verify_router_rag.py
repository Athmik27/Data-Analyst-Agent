import sqlite3

import pytest

from dab.agent.verify import verify_report
from dab.config import Settings
from dab.rag import DictionaryIndex
from dab.router import Router, complexity_score

SOURCE = [4576859.0, 4886324.5, 124.0, 36.12, 0.0631]


def test_grounded_numbers_pass():
    r = verify_report("Q3 revenue was 4,576,859.00 across 124 customers [S1].", SOURCE)
    assert r.ok, r.ungrounded


@pytest.mark.parametrize("text", ["revenue was $4.58M", "revenue was 4.6M", "a decline of -4,576,859", "share was 36.1%"])
def test_formats_and_roundings_pass(text):
    assert verify_report(text, SOURCE).ok


def test_invented_number_is_caught():
    r = verify_report("Revenue was 9,999,999 in Q3.", SOURCE)
    assert not r.ok and "9,999,999" in r.ungrounded


def test_years_small_ints_and_question_numbers_are_ignored():
    assert verify_report("In 2025 the top 5 items, 3 of them in Q3, grew.", SOURCE).ok
    assert verify_report("There were 77 widgets.", SOURCE, allowed_text="show 77 widgets").ok


def test_percent_matches_fraction_form():
    assert verify_report("Value was 6.31%", SOURCE).ok


# ---------------------------------------------------------------- router
def _router(policy):
    return Router(Settings(routing_policy=policy))


def test_policy_baselines():
    assert _router("always_small").pick("planner").tier == "small"
    assert _router("always_large").pick("sql_writer").tier == "large"


def test_cascade_small_first_then_escalates():
    r = _router("cascade")
    assert r.pick("sql_writer", "count rows", attempt=0).tier == "small"
    assert r.pick("sql_writer", "count rows", attempt=1).tier == "large"
    assert r.pick("planner").tier == "large" and r.pick("synthesizer").tier == "large"


def test_heuristic_uses_complexity():
    r = _router("heuristic")
    assert r.pick("sql_writer", "How many customers are there?").tier == "small"
    hard = "Why did revenue drop and compare growth by region"
    assert complexity_score(hard) >= 2 and r.pick("sql_writer", hard).tier == "large"


# ------------------------------------------------------------------- rag
def test_core_definitions_are_always_retrieved(db_path):
    idx = DictionaryIndex.from_sources(db_path)
    titles = [c.title for c in idx.search("how many customers by segment", k=3)]
    assert "Business definitions" in titles


def test_schema_chunk_found_by_table_name(db_path):
    idx = DictionaryIndex.from_sources(db_path)
    titles = [c.title for c in idx.search("units per product in order_items", k=3)]
    assert any("order_items" in t for t in titles)


def test_works_on_arbitrary_uploaded_database(tmp_path):
    db = tmp_path / "other.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE tickets (id INTEGER PRIMARY KEY, severity TEXT, opened_date TEXT)")
    con.executemany("INSERT INTO tickets VALUES (?,?,?)", [(1, "high", "2025-01-02"), (2, "low", "2025-02-03")])
    con.commit()
    con.close()
    idx = DictionaryIndex.from_sources(db)
    assert "tickets" in idx.context_for("how many high severity tickets")
    assert all(not c.id.startswith("dict:") for c in idx.chunks)  # bundled dictionary is skipped

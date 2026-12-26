import asyncio
import json
from pathlib import Path

import pytest

from dab.tools import SQLTool
from evals.metrics import mentions_all, results_match
from evals.run_evals import load_cases, main, summarize

DATASET = Path(__file__).resolve().parents[1] / "evals" / "dataset.jsonl"


def test_results_match_semantics():
    assert results_match([("a", 1.0), ("b", 2.0)], [("b", 2.001), ("a", 1.0)])  # row order + float noise
    assert results_match([("a", 1)], [(1, "a")])  # column order
    assert not results_match([("a", 1)], [("a", 2)])
    assert not results_match([("a", 1)], [("a", 1), ("b", 2)])
    assert not results_match([("a", 1)], [("a", 1, "extra")])


def test_mentions_all_is_case_insensitive():
    assert mentions_all("WEST hardware fell", ["West", "Hardware"]) and not mentions_all("West fell", ["Hardware"])


def test_every_golden_query_is_valid_and_returns_rows(db_path):
    tool = SQLTool(db_path)
    sql_cases = [c for c in load_cases(DATASET) if c["kind"] == "sql"]
    assert len(sql_cases) >= 15
    for c in sql_cases:
        assert tool.run(c["golden_sql"]).row_count > 0, c["id"]


def test_dataset_is_well_formed():
    cases = load_cases(DATASET)
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    assert {c["kind"] for c in cases} == {"sql", "insight", "safety"}
    assert all(c["difficulty"] in ("easy", "medium", "hard") for c in cases)


def test_harness_end_to_end_with_ci_gate(tmp_path):
    rc = main(["--policy", "cascade", "--out", str(tmp_path), "--min-accuracy", "1.0", "--min-grounded", "1.0"])
    assert rc == 0
    runs = json.loads(next(tmp_path.glob("2*.json")).read_text())
    s = runs[0]["summary"]
    assert s["accuracy"] == 1.0 and s["accuracy_by_kind"]["safety"] == 1.0
    assert (tmp_path / "latest.md").exists()


def test_ci_gate_fails_when_the_policy_is_too_weak(tmp_path):
    assert main(["--policy", "always_small", "--out", str(tmp_path), "--min-accuracy", "0.9"]) == 1


def test_summarize_handles_empty_groups():
    rows = [{"kind": "sql", "difficulty": "easy", "passed": True, "verified": True, "status": "ok",
             "escalated": False, "cost_usd": 0.1, "llm_calls": 2, "latency_s": 0.5}]
    s = summarize(rows)
    assert s["accuracy"] == 1.0 and s["accuracy_by_difficulty"]["hard"] is None


def test_mcp_server_exposes_guarded_tools(settings):
    pytest.importorskip("mcp")
    from dab.mcp_server.server import build_server

    server = build_server(settings)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"describe_schema", "run_sql", "chart_from_sql", "analyze"} <= names
    ok = asyncio.run(server.call_tool("run_sql", {"query": "SELECT COUNT(*) AS n FROM customers"}))
    assert "400" in str(ok.content[0].text)
    bad = asyncio.run(server.call_tool("run_sql", {"query": "DROP TABLE orders"}))
    assert "ERROR" in str(bad.content[0].text)

import io
import sqlite3

import pytest
from fastapi.testclient import TestClient

from dab.api import create_app
from dab.errors import DabError
from dab.ingest import ingest_csv, sanitize_identifier
from dab.tools import describe_database


@pytest.fixture()
def client(settings, monkeypatch):
    monkeypatch.delenv("DAB_API_KEY", raising=False)
    with TestClient(create_app(settings)) as c:
        yield c


def test_health_is_open(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_analyze_returns_a_full_result(client):
    r = client.post("/analyze", json={"question": "What is the revenue by quarter?"})
    body = r.json()
    assert r.status_code == 200 and body["status"] == "ok" and body["verified"]
    assert body["usage"]["llm_calls"] >= 3 and body["steps"][0]["sql"]


def test_analyze_validates_input(client):
    assert client.post("/analyze", json={"question": ""}).status_code == 422
    assert client.post("/analyze", json={"question": "x" * 2001}).status_code == 422


def test_blocked_request_is_reported_not_an_http_error(client):
    r = client.post("/analyze", json={"question": "Delete all cancelled orders"})
    assert r.status_code == 200 and r.json()["status"] == "blocked"


def test_api_key_is_enforced_when_configured(client, monkeypatch):
    monkeypatch.setenv("DAB_API_KEY", "s3cret")
    assert client.get("/health").status_code == 200
    assert client.get("/schema").status_code == 401
    assert client.get("/schema", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/schema", headers={"X-API-Key": "s3cret"}).status_code == 200


def test_chart_and_trace_endpoints_reject_path_tricks(client):
    assert client.get("/charts/..%2F..%2Fetc%2Fpasswd").status_code in (400, 404)
    assert client.get("/charts/notachart.png").status_code == 400
    assert client.get("/traces/not-a-run-id").status_code == 400


def test_chart_and_trace_roundtrip(client):
    run = client.post("/analyze", json={"question": "Why did revenue drop in Q3?"}).json()
    chart = run["charts"][0].rsplit("/", 1)[-1]
    assert client.get(f"/charts/{chart}").headers["content-type"] == "image/png"
    assert client.get(f"/traces/{run['run_id']}").json()[0]["kind"] == "summary"


def test_csv_upload_then_schema(client):
    csv = b"Ticket ID,Severity,Opened Date\n1,high,2025-01-02\n2,low,03/04/2025\n"
    r = client.post("/upload", files={"file": ("support tickets.csv", io.BytesIO(csv), "text/csv")})
    assert r.status_code == 200 and r.json()["table"] == "support_tickets"
    tables = {t["table"] for t in client.get("/schema").json()["tables"]}
    assert "support_tickets" in tables
    dup = client.post("/upload", files={"file": ("support tickets.csv", io.BytesIO(csv), "text/csv")})
    assert dup.status_code == 400  # table exists, replace not requested


# ------------------------------------------------------------------ ingest
def test_identifier_sanitising():
    assert sanitize_identifier('a"; DROP TABLE x;--') == "a_drop_table_x"
    assert sanitize_identifier("2025 sales") == "t_2025_sales"
    assert sanitize_identifier("sqlite_master").startswith("t_")


def test_hostile_headers_and_duplicate_columns_are_neutralised(tmp_path):
    db = tmp_path / "u.db"
    csv = io.StringIO('name,name,"x"" ; DROP TABLE orders; --"\na,b,c\n')
    info = ingest_csv(db, csv, "weird")
    assert info["columns"] == ["name", "name_1", "x_drop_table_orders"]
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM weird").fetchone()[0] == 1


def test_dates_are_normalised_to_iso(tmp_path):
    db = tmp_path / "u.db"
    ingest_csv(db, io.StringIO("order_date,amt\n03/04/2025,1\n04/05/2025,2\n"), "t")
    cols = {t["table"]: t for t in describe_database(db)}["t"]["columns"]
    shown = cols[0].get("values") or list(cols[0]["range"])  # few distinct values are listed, many give a range
    assert cols[0]["name"] == "order_date" and all(str(v).startswith("2025-") for v in shown)


def test_empty_and_oversized_csv_rejected(tmp_path):
    with pytest.raises(DabError):
        ingest_csv(tmp_path / "a.db", io.StringIO(""), "t")
    with pytest.raises(DabError, match="more than"):
        ingest_csv(tmp_path / "b.db", io.StringIO("a\n" + "1\n" * 20), "t", max_rows=10)

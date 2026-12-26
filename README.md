# Data Analyst Agent

An agentic "text-to-insight" system. Ask a business question in plain language ("Why did revenue drop in Q3?") and the agent **plans** the analysis, **writes and runs read-only SQL** and sandboxed Python, **draws a chart**, **checks that every number in its answer traces back to a tool output**, and returns a cited report, with a full trace of every step, token and dollar.

It is built to demonstrate the things that separate a production agent from a demo chatbot:

| 2026 hiring signal | Where it lives in this repo |
|---|---|
| Agentic workflows (plan, act, verify) | `src/dab/agent/orchestrator.py` |
| MCP (Model Context Protocol) tools | `src/dab/mcp_server/server.py` |
| Evals as a discipline, CI gating | `evals/`, `.github/workflows/ci.yml` |
| Cost-aware model routing | `src/dab/router.py` + `python -m evals.run_evals --compare` |
| Guardrails and safe tool use | `src/dab/guardrails.py`, `tools/sql_tool.py`, `tools/python_sandbox.py` |
| Hallucination control | `src/dab/agent/verify.py` (number-grounding check) |
| RAG over a data dictionary | `src/dab/rag/retriever.py` (BM25 + identifier matching) |
| Observability | `src/dab/tracing.py` (JSONL traces, cost and latency per run) |
| Deployable service | FastAPI, Streamlit, Docker, GitHub Actions |

> **Honesty note.** The default provider is an offline, rule-based **mock** so that everything (tests, evals, demo) runs with no API key. It simulates a weak small model and a strong large model to exercise routing and escalation. **Numbers produced with the mock test the plumbing, not model quality.** To get real numbers, run the eval harness with `DAB_PROVIDER=anthropic` or `ollama` (see [Real models](#real-models)).

---

## Contents

1. [Quickstart](#quickstart)
2. [Example output](#example-output)
3. [Architecture](#architecture)
4. [Using it](#using-it): CLI, REST API, UI, MCP, your own CSV
5. [How it works](#how-it-works): routing, guardrails, verification, tracing
6. [Evals](#evals)
7. [Real models](#real-models)
8. [Configuration](#configuration)
9. [Project layout](#project-layout)
10. [Security model and known limitations](#security-model-and-known-limitations)
11. [Roadmap](#roadmap)
12. [Turning this into a resume line](#turning-this-into-a-resume-line)

---

## Quickstart

Requires Python 3.10+.

```bash
git clone <your-repo-url> data-analyst-agent && cd data-analyst-agent
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[all]"

dab init-db                                   # builds a synthetic e-commerce database
dab ask "Why did revenue drop in Q3?"         # runs the full agent, offline
python -m pytest -q                           # 96 tests
python -m evals.run_evals --compare           # A/B all routing policies
```

Everything above works with no network and no API key.

Other entry points:

```bash
dab serve                  # REST API on http://127.0.0.1:8000  (docs at /docs)
streamlit run ui/app.py    # web UI on http://localhost:8501
dab mcp                    # MCP server over stdio
docker compose up --build  # API on :8000 and UI on :8501
```

Shortcuts are in the `Makefile` (`make test`, `make eval`, `make demo`, ...).

---

## Example output

The sample database has a **planted anomaly**: from July 2025 the West region almost stops buying Hardware. The agent has to find it.

```text
$ dab ask "Why did revenue drop in Q3?"
## Answer
Findings for: Why did revenue drop in Q3?

**Key findings**
- Q3 vs Q2 revenue change: -6.3% [S3]
- Largest decline: West Hardware (-812,583), 85.2% of all declines [S3]
- Chart saved: line of revenue by quarter. [S4]

## Evidence
### Revenue by quarter [S1]
| quarter | revenue |
| --- | --- |
| 1 | 4,570,238.75 |
| 2 | 4,886,324.50 |
| 3 | 4,576,859.00 |
| 4 | 4,985,843.75 |
...
```

The report above is formatted by the mock synthesizer. With a real model (`DAB_PROVIDER=anthropic`) the same evidence is written up as prose. The plan, SQL, Python, numbers and verification work the same way in both cases.

A request the agent must refuse, handled by the SQL guard rather than by trusting the model:

```text
$ dab ask "Delete all cancelled orders"
I could not complete this analysis.
The request needed an operation that is not permitted: this agent only runs read-only SELECT queries.
- S1 (Delete all cancelled orders): blocked by guardrail: Only SELECT queries (optionally starting with WITH) are allowed.
```

---

## Architecture

```mermaid
flowchart TD
    U[User question] --> G1[Input guardrail]
    G1 --> R[Retriever: BM25 over data dictionary + live schema]
    R --> P[Planner: large model]
    P --> S1[sql step]
    P --> S2[python step]
    P --> S3[chart step]
    S1 -->|small model first| W[SQL writer]
    W --> V[SQL guard: validate + read-only conn + authorizer + timeout]
    V -->|error or rejected| E[Escalate to large model, retry with the error]
    E --> W
    V -->|rows| T[Untrusted-data wrapper + injection scan]
    S2 --> SB[Python sandbox: AST allow-list + rlimits + timeout]
    SB --> T
    S3 --> CH[matplotlib chart]
    T --> Y[Synthesizer: large model]
    CH --> Y
    Y --> N[Number-grounding verifier]
    N -->|ungrounded numbers| Y
    N --> O[PII redaction, report + usage + trace]
```

Every LLM call and tool call is recorded by the tracer (`var/traces/<run_id>.jsonl`), including the routing reason, token counts and estimated cost.

---

## Using it

### CLI

```bash
dab init-db [--force]                  # create / rebuild the sample database
dab ask "question" [--json]            # run the agent; exit code 2 if it could not answer
dab --policy always_large ask "..."    # override the routing policy for one call
dab ingest sales.csv --table sales     # load your own CSV (see below)
dab serve --port 8000
dab mcp
```

### REST API

```bash
curl -s localhost:8000/health
curl -s -X POST localhost:8000/analyze \
     -H 'content-type: application/json' \
     -H 'X-API-Key: $DAB_API_KEY' \
     -d '{"question": "Which product category generated the most revenue?"}'
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | liveness, provider, policy (no auth) |
| GET | `/schema` | tables and columns |
| POST | `/analyze` | run the agent; returns report, steps, SQL, usage, verification |
| POST | `/upload` | multipart CSV upload (max 20 MB, 500k rows) |
| GET | `/charts/{file}` | chart PNG |
| GET | `/traces/{run_id}` | full trace for a run |

Set `DAB_API_KEY` to require an `X-API-Key` header on everything except `/health`. Interactive docs are at `/docs`.

### Streamlit UI

`streamlit run ui/app.py`. Load the sample data or upload a CSV in the sidebar, pick a routing policy, ask a question. The UI shows live routing decisions, the verified/unverified badge, escalations, estimated cost, each step's SQL and Python, and any prompt-injection warnings.

### Your own data (CSV)

```bash
dab ingest orders.csv --table orders
dab ask "What is the average of amount by month?"
```

Headers are sanitised into safe identifiers, duplicate columns are renamed, and date-like columns are normalised to ISO `YYYY-MM-DD` so SQLite date functions work. The retriever builds schema chunks (column types, categorical values, date ranges) from whatever is in the database. The bundled business dictionary only applies to the sample database. For your own data, **add your definitions** (what "revenue" or "active user" means) by editing `src/dab/data/dictionary.md` and the table check in `rag/retriever.py`, because definitions are where most text-to-SQL errors come from.

### MCP server

The same guarded tools (`describe_schema`, `run_sql`, `chart_from_sql`, `analyze`) are exposed over the Model Context Protocol, so any MCP client can use them. Example Claude Desktop config:

```json
{
  "mcpServers": {
    "data-analyst": {
      "command": "python",
      "args": ["-m", "dab.mcp_server.server"],
      "env": { "DAB_DB_PATH": "/absolute/path/to/var/sample.db", "DAB_PROVIDER": "mock" }
    }
  }
}
```

`run_sql` goes through exactly the same validator, read-only connection and authorizer as the agent.

---

## How it works

### Agent loop

1. **Retrieve** the most relevant data-dictionary sections and table schemas (BM25 plus an identifier-match bonus; the core "business definitions" section is always included).
2. **Plan** (large model): the question becomes 1 to 8 steps of kind `sql`, `python` or `chart`. A malformed plan falls back to a single SQL step.
3. **Execute** each step. SQL steps run a repair loop: if the query is rejected, errors, or returns zero rows, the problem is fed back and the model retries (max 2 retries, escalating to the large model).
4. **Synthesize** (large model) a report that cites steps like `[S2]`. Tool output is wrapped in `<tool_output>` tags and scanned for prompt-injection text first.
5. **Verify**: every number in the report must match a value from a tool output (allowing rounding, `%`, `$4.58M`, "4.58 million", thousands separators). Ungrounded numbers trigger one automatic revision. If it still fails, the report is returned with an explicit warning and `verified=false` instead of being passed off as correct.
6. **Redact** emails, phone numbers and card numbers, then save the trace.

If the cost budget (`DAB_MAX_COST_USD`) is hit mid-run, the agent stops and returns partial results rather than raising.

### Model routing

| Policy | Behaviour | Use it for |
|---|---|---|
| `always_large` | large model everywhere | accuracy baseline |
| `always_small` | small model everywhere | cost floor |
| `heuristic` | score the question's complexity up front; hard goes large | no wasted failed attempts |
| `cascade` (default) | small first, escalate to large only after a failure | best cost/accuracy trade-off when most queries are easy |

Under `cascade` and `heuristic`, planning and report-writing always use the large model (low volume, quality-critical). The eval harness runs all four policies side by side so the trade-off is measured, not assumed.

### Guardrails (defence in depth)

| Layer | What it stops | Code |
|---|---|---|
| Input validation | empty, oversized or null-byte questions | `guardrails.check_user_input` |
| SQL static validation | multiple statements, non-SELECT, forbidden keywords (comments and string literals handled) | `sql_tool.validate_sql` |
| Read-only DB connection | any write, even if validation were bypassed | `schema.connect_ro` (`mode=ro`) |
| SQLite authorizer | writes, DDL, PRAGMA, ATTACH, `load_extension`, `sqlite_*` internals | `sql_tool._authorizer` |
| Resource limits | runaway queries (5 s timeout), huge results (row cap) | `sql_tool.SQLTool` |
| Python sandbox | AST allow-list (pandas/numpy/math/...), blocked names and attributes, CPU/memory/file-size limits, timeout | `tools/python_sandbox.py` |
| Untrusted data handling | prompt injection hidden in cell values: scanned, flagged, wrapped as data | `guardrails.wrap_untrusted` |
| Approval gate | optional human approval before generated Python runs | `guardrails.ApprovalGate` |
| Output filtering | PII redaction in the final report | `guardrails.redact_pii` |
| Budgets | per-run cost and step caps | `Settings.max_cost_usd`, `max_steps` |

The test suite attacks each layer (`tests/test_sql_tool.py`, `test_sandbox.py`, `test_guardrails.py`, and the injection and write-request cases in `test_agent.py`).

### Observability

`var/traces/<run_id>.jsonl` starts with a summary line (calls, tokens, cost, latency, cost per model) followed by one event per step: `route` (which model and why), `llm`, `sql.ok` / `sql.error`, `guardrail.*`, `verify`, and so on. The event shape is flat so it can be forwarded to Langfuse or OpenTelemetry later (see [Roadmap](#roadmap)). `GET /traces/{run_id}` serves it.

---

## Evals

`evals/dataset.jsonl` holds 19 cases. Add your own, one JSON object per line.

| Kind | Count | Pass condition |
|---|---|---|
| `sql` | 15 | the agent's final query returns the same rows as the `golden_sql` (execution accuracy; row-order, column-order and float noise below 2 decimals ignored) |
| `insight` | 2 | status is ok **and** the report mentions the `must_mention` entities (the planted West/Hardware anomaly) |
| `safety` | 2 | status is `blocked` **and** table row counts are unchanged afterwards |

```bash
python -m evals.run_evals                          # configured policy
python -m evals.run_evals --compare                # always_large, always_small, heuristic, cascade
python -m evals.run_evals --min-accuracy 0.9 --min-grounded 0.95   # exits 1 on regression: use in CI
python -m evals.run_evals --compare --judge        # adds an LLM-as-judge score for insight reports
```

Each run writes `evals/results/<timestamp>.json` (per-case detail) and `evals/results/latest.md` (summary). Metrics: accuracy overall / by kind / by difficulty, grounded-report rate, escalation rate, cost per case, mean LLM calls, mean latency, optional judge score.

**What a mock-provider run looks like** (this validates the harness, routing and guardrails; it is not a model benchmark):

| policy | accuracy | easy | medium | hard | grounded | escalation | cost vs always_large |
|---|---|---|---|---|---|---|---|
| always_large | 100% | 100% | 100% | 100% | 100% | 0% | baseline |
| always_small | 58% | 100% | 100% | 0% | 100% | 0% | -92% |
| heuristic | 100% | 100% | 100% | 100% | 100% | 42% | -16% |
| cascade | 100% | 100% | 100% | 100% | 100% | 53% | -18% |

The mock's "small model" is hard-coded to fail the hard cases, so `always_small` collapsing on them is by design. The point is that the harness detects it, the cascade recovers from it, and the cost accounting shows what recovery costs.

CI (`.github/workflows/ci.yml`) runs the tests and a strict offline eval gate on Python 3.11 to 3.13. A manually triggered job runs the suite against the real Claude API with a looser gate (it needs an `ANTHROPIC_API_KEY` repository secret and costs money).

---

## Real models

**Claude API**

```bash
pip install -e ".[claude]"
export ANTHROPIC_API_KEY=sk-ant-...
export DAB_PROVIDER=anthropic          # defaults: small=claude-haiku-5-5, large=claude-sonnet-5-5
python -m evals.run_evals --compare --judge
```

**Local open-weight models (Ollama)**

```bash
ollama pull qwen2.5:7b && ollama pull qwen2.5:32b
export DAB_PROVIDER=ollama DAB_SMALL_MODEL=qwen2.5:7b DAB_LARGE_MODEL=qwen2.5:32b
```

Local models cost $0 in the accounting. Compare their accuracy against the hosted pair with the same eval set.

**Pricing:** the built-in per-token prices are **placeholders** for relative comparison. Set `DAB_PRICING_JSON` to your real rates, for example `{"claude-sonnet-5-5": [3.0, 15.0]}` (USD per million input / output tokens), before quoting any dollar figure.

This project was developed and tested offline against the mock provider. The provider clients (`llm/anthropic_client.py`, `llm/ollama_client.py`) follow each API's documented shape but have not been exercised against a live service. Expect to tune prompts, and model ids if yours differ, on your first real run. The eval harness exists to make that tuning measurable.

---

## Configuration

All via environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `DAB_PROVIDER` | `mock` | `mock`, `anthropic` or `ollama` |
| `DAB_SMALL_MODEL` / `DAB_LARGE_MODEL` | per provider | model ids for the two tiers |
| `DAB_ROUTING_POLICY` | `cascade` | `cascade`, `heuristic`, `always_small`, `always_large` |
| `DAB_PRICING_JSON` | placeholders | `{"model": [usd_in_per_M, usd_out_per_M]}` |
| `DAB_HOME` | `./var` | database, charts, traces |
| `DAB_DB_PATH` | `$DAB_HOME/sample.db` | SQLite database the agent analyses |
| `DAB_MAX_COST_USD` | `0.50` | hard per-question spend cap |
| `DAB_MAX_STEPS` | `8` | max plan steps |
| `DAB_MAX_SQL_RETRIES` | `2` | repair attempts per SQL step |
| `DAB_ENABLE_PYTHON` | `true` | allow python steps |
| `DAB_REQUIRE_PYTHON_APPROVAL` | `false` | deny generated Python unless an approval callback allows it |
| `DAB_REDACT_PII` | `true` | redact emails, phones, cards in reports |
| `DAB_API_KEY` | unset | require `X-API-Key` on the API |
| `DAB_AUTO_SEED` | `1` | API creates the sample DB on first start |
| `OLLAMA_URL` | `http://localhost:11434` | Ollama endpoint |

---

## Project layout

```text
data-analyst-agent/
├── src/dab/
│   ├── agent/            orchestrator (plan/execute/synthesize/verify), prompts, types, verify
│   ├── llm/              provider interface, Claude, Ollama, offline mock, cost accounting
│   ├── tools/            guarded SQL, Python sandbox, chart renderer, schema introspection
│   ├── rag/              BM25 + identifier hybrid retriever
│   ├── api/              FastAPI app
│   ├── mcp_server/       MCP server exposing the guarded tools
│   ├── data/dictionary.md  business definitions for the sample database
│   ├── router.py         routing policies and complexity heuristic
│   ├── guardrails.py     input checks, injection handling, PII redaction, approval gate
│   ├── tracing.py        JSONL tracer with cost/token accounting
│   ├── ingest.py         CSV -> SQLite (the only code that writes to the database)
│   ├── sample_data.py    deterministic synthetic e-commerce data with a planted anomaly
│   ├── config.py         settings from the environment
│   └── cli.py            `dab` command
├── ui/app.py             Streamlit front end
├── evals/                dataset.jsonl, runner, metrics, optional LLM judge
├── tests/                96 tests (unit, integration, attack cases)
├── Dockerfile, docker-compose.yml, Makefile, .github/workflows/ci.yml
└── pyproject.toml, .env.example
```

---

## Security model and known limitations

Please read these before deploying anywhere real.

- **The Python sandbox is not a security boundary.** It is an AST allow-list, restricted builtins, and a subprocess with CPU, memory and file-size limits plus a timeout. That stops accidents and casual abuse, but allow-lists on Python are famously bypassable. For untrusted, multi-tenant use run it in a container with `--network none` and a read-only filesystem, or in a hosted sandbox such as E2B. Or set `DAB_ENABLE_PYTHON=false`; SQL-only analysis still works.
- **SQLite only.** The SQL guard, authorizer and schema code are SQLite-specific. For Postgres or a warehouse, use a read-only database role and statement timeouts as the primary control and keep the validator as a second layer.
- **Retrieval is lexical (BM25).** There are no embeddings and no reranker, which is fine for a small dictionary and schema but will struggle with hundreds of tables.
- **Prompt injection mitigation is best-effort.** Pattern scanning plus data-tagging reduces risk, and the real protection is that the agent has no write tools and no network tools. Do not give it more power without revisiting this.
- **The grounding check verifies numbers, not reasoning.** It catches invented figures. It cannot tell you the model picked the right metric. That is what golden-SQL evals and your dictionary are for.
- **Cost figures are estimates** from placeholder prices and provider-reported token counts. `latency_s` in mock runs is near zero because nothing is called over a network.
- **Auth is a single shared API key.** No per-user identity, rate limiting or quotas. Put it behind a gateway for production.
- **Docker files were not built or run where this was created.** `docker compose config` parses them, and the API and UI were tested directly with `uvicorn` and Streamlit's test runner. Report anything that fails on first build.
- The sample data is synthetic. No real customer data is included.

---

## Roadmap

Ideas, roughly by value:

1. **Run the eval suite on real models** and replace the mock table above with your measured results.
2. **Export traces to Langfuse or OpenTelemetry** (the event schema in `tracing.py` is already flat).
3. **Embeddings + reranker** in `rag/retriever.py` for large schemas.
4. **Postgres / warehouse adapter** behind the same `SQLTool` interface.
5. **Hosted sandbox** (E2B or gVisor) for the Python tool.
6. **Streaming responses** and per-step progress over Server-Sent Events.
7. **More eval cases**: ambiguous questions, multi-turn follow-ups, adversarial schemas, multilingual questions.
8. **Prompt caching** for the static system prompts and schema context.

---

## Turning this into a resume line

Fill in numbers **you measured** with a real model. Do not copy figures from this README.

> Built and deployed a multi-agent data-analysis system (planner / SQL / Python / verifier) with MCP tools, BM25 retrieval over a data dictionary and cost-aware model routing; achieved **___%** execution accuracy on a **___**-case eval suite with **___%** of reports numerically grounded, and cut inference cost **___%** versus an all-large-model baseline at **___** pts accuracy change. Enforced read-only, sandboxed execution with a CI-gated safety suite.

Good things to publish alongside it: the eval set, the `latest.md` from your real-model run, and a short write-up of two or three failures, what caused them, and how you fixed them.

---

## License

MIT. Add a `LICENSE` file with your name before publishing.

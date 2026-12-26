"""Streamlit front end.   Run:  streamlit run ui/app.py"""

from __future__ import annotations

import io

import streamlit as st

from dab.agent import Analyst
from dab.config import ROUTING_POLICIES, Settings
from dab.errors import DabError
from dab.ingest import ingest_csv
from dab.sample_data import build_sample_db
from dab.tools import describe_database

st.set_page_config(page_title="Data Analyst Agent", page_icon="📊", layout="wide")

EXAMPLES = [
    "Why did revenue drop in Q3?",
    "What is the revenue by quarter?",
    "Which product category generated the most revenue?",
    "What is the refund rate by region?",
    "Who are the top 3 customers by revenue?",
]

base = Settings.from_env()

with st.sidebar:
    st.header("Settings")
    policy = st.selectbox("Routing policy", ROUTING_POLICIES, index=ROUTING_POLICIES.index(base.routing_policy))
    st.caption(f"Provider: `{base.provider}`  |  small: `{base.small_model}`  |  large: `{base.large_model}`")
    if base.provider == "mock":
        st.info("Mock provider: offline and deterministic. Set DAB_PROVIDER=anthropic or ollama for a real model.")
    st.divider()
    st.subheader("Data")
    if st.button("Load sample e-commerce data"):
        build_sample_db(base.db_path, force=True)
        st.success("Sample database ready.")
    up = st.file_uploader("...or upload a CSV", type=["csv"])
    if up is not None and st.button("Import CSV"):
        try:
            info = ingest_csv(base.db_path, io.BytesIO(up.getvalue()), up.name.rsplit(".", 1)[0], replace=True)
            st.success(f"Loaded {info['rows']:,} rows into `{info['table']}`.")
        except DabError as e:
            st.error(str(e))
    if base.db_path.exists():
        with st.expander("Schema"):
            for t in describe_database(base.db_path):
                st.markdown(f"**{t['table']}** ({t['rows']:,} rows)")
                st.caption(", ".join(c["name"] for c in t["columns"]))

st.title("📊 Data Analyst Agent")
st.caption("Plans, queries, verifies and explains. Read-only by design.")

if "q" not in st.session_state:
    st.session_state.q = EXAMPLES[0]
cols = st.columns(len(EXAMPLES))
for col, ex in zip(cols, EXAMPLES):
    if col.button(ex, use_container_width=True):
        st.session_state.q = ex

question = st.text_area("Ask a question about your data", key="q", height=80)

if st.button("Analyze", type="primary"):
    if not base.db_path.exists():
        st.error("No database yet. Load the sample data or upload a CSV in the sidebar.")
        st.stop()
    settings = base.with_(routing_policy=policy)
    log = st.status("Working...", expanded=True)

    def on_event(ev: dict) -> None:
        if ev["kind"] == "plan":
            log.write("Plan: " + " -> ".join(f"{s['id']} {s['kind']}" for s in ev["steps"]))
        elif ev["kind"] == "route":
            log.write(f"`{ev['role']}` routed to `{ev['model']}` ({ev['reason']})")
        elif ev["kind"].startswith("guardrail"):
            log.write(f"Guardrail: {ev['kind']}")

    try:
        result = Analyst(settings, listener=on_event).run(question)
    except DabError as e:
        log.update(label="Failed", state="error")
        st.error(str(e))
        st.stop()
    log.update(label=f"Done ({result.status})", state="complete" if result.status == "ok" else "error")

    u = result.usage
    m = st.columns(5)
    m[0].metric("Status", result.status)
    m[1].metric("Verified", "yes" if result.verified else "NO")
    m[2].metric("LLM calls", u["llm_calls"])
    m[3].metric("Escalations", result.escalations)
    m[4].metric("Est. cost", f"${u['cost_usd']:.4f}")
    if result.security_flags:
        st.warning("Prompt-injection-like content was found in the data and ignored: " + "; ".join(result.security_flags))

    st.markdown(result.report)
    for chart in result.charts:
        st.image(chart)
    with st.expander("Steps, SQL and code"):
        for s in result.steps:
            st.markdown(f"**{s.step.id} · {s.step.kind}** — {s.step.goal}  \nmodels: `{', '.join(s.models) or 'n/a'}`  ·  attempts: {s.attempts}")
            if s.sql:
                st.code(s.sql, language="sql")
            if s.code:
                st.code(s.code, language="python")
            if s.error and not s.ok:
                st.error(s.error)
    with st.expander("Usage by model"):
        st.json(u["by_model"])

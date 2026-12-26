"""Deterministic offline "LLM" for tests, CI and the zero-setup demo.

It is a rule-based stand-in, NOT a language model. It exists so the whole pipeline (routing,
retries, guardrails, verification, tracing, evals) can run without network access or an API
key. It also simulates a capability gap: `mock-small` fails on questions flagged as hard, so the
router's escalation logic has something to do. Accuracy and cost numbers produced with the mock
demonstrate the plumbing only; benchmark with a real provider (DAB_PROVIDER=anthropic|ollama).
"""

from __future__ import annotations

import json
import re

from ..errors import LLMError
from .base import LLMClient, LLMResponse, estimate_cost

REV = "SUM(oi.quantity * p.unit_price * (1 - oi.discount))"
ITEMS = "FROM order_items oi JOIN orders o ON o.id = oi.order_id JOIN products p ON p.id = oi.product_id"
CUST = "JOIN customers c ON c.id = o.customer_id"
DONE = "o.status = 'completed'"
QTR = "(CAST(strftime('%m', o.order_date) AS INTEGER) + 2) / 3"

# (regex on the step goal, SQL, hard?) - first match wins, so specific patterns come first.
TEMPLATES: list[tuple[str, str, bool]] = [
    (r"how many customers.*region",
     "SELECT region, COUNT(*) AS customers FROM customers GROUP BY region ORDER BY customers DESC", False),
    (r"total revenue",
     f"SELECT {REV} AS revenue {ITEMS} WHERE {DONE}", False),
    (r"monthly revenue|revenue (by|per) month",
     f"SELECT strftime('%Y-%m', o.order_date) AS month, {REV} AS revenue {ITEMS} WHERE {DONE} GROUP BY month ORDER BY month", False),
    (r"revenue (by|per) quarter|quarterly revenue",
     f"SELECT {QTR} AS quarter, {REV} AS revenue {ITEMS} WHERE {DONE} GROUP BY quarter ORDER BY quarter", False),
    (r"category.*(most|highest|top).*revenue|(most|highest|top).*revenue.*category",
     f"SELECT p.category, {REV} AS revenue {ITEMS} WHERE {DONE} GROUP BY p.category ORDER BY revenue DESC LIMIT 1", False),
    (r"top (\d+) products by units",
     f"SELECT p.name, SUM(oi.quantity) AS units {ITEMS} WHERE {DONE} GROUP BY p.id, p.name ORDER BY units DESC, p.name LIMIT {{N}}", False),
    (r"average order value|\baov\b",
     f"SELECT {REV} / COUNT(DISTINCT o.id) AS aov {ITEMS} WHERE {DONE}", False),
    (r"(cancelled|refunded).*orders|orders.*(cancelled|refunded)",
     "SELECT status, COUNT(*) AS orders FROM orders WHERE status IN ('cancelled', 'refunded') GROUP BY status ORDER BY status", False),
    (r"revenue (by|per) (customer )?segment",
     f"SELECT c.segment, {REV} AS revenue {ITEMS} {CUST} WHERE {DONE} GROUP BY c.segment ORDER BY revenue DESC", False),
    # --- harder: multi-join, windows, period comparisons -----------------------------------
    (r"q2.*q3.*region and category",
     f"SELECT c.region, p.category, "
     f"SUM(CASE WHEN {QTR} = 2 THEN oi.quantity * p.unit_price * (1 - oi.discount) ELSE 0 END) AS q2_revenue, "
     f"SUM(CASE WHEN {QTR} = 3 THEN oi.quantity * p.unit_price * (1 - oi.discount) ELSE 0 END) AS q3_revenue, "
     f"SUM(CASE WHEN {QTR} = 3 THEN oi.quantity * p.unit_price * (1 - oi.discount) ELSE 0 END) - "
     f"SUM(CASE WHEN {QTR} = 2 THEN oi.quantity * p.unit_price * (1 - oi.discount) ELSE 0 END) AS change "
     f"{ITEMS} {CUST} WHERE {DONE} GROUP BY c.region, p.category ORDER BY change ASC", True),
    (r"q2.*q3.*region|change.*region.*q3",
     f"SELECT c.region, "
     f"SUM(CASE WHEN {QTR} = 2 THEN oi.quantity * p.unit_price * (1 - oi.discount) ELSE 0 END) AS q2_revenue, "
     f"SUM(CASE WHEN {QTR} = 3 THEN oi.quantity * p.unit_price * (1 - oi.discount) ELSE 0 END) AS q3_revenue, "
     f"SUM(CASE WHEN {QTR} = 3 THEN oi.quantity * p.unit_price * (1 - oi.discount) ELSE 0 END) - "
     f"SUM(CASE WHEN {QTR} = 2 THEN oi.quantity * p.unit_price * (1 - oi.discount) ELSE 0 END) AS change "
     f"{ITEMS} {CUST} WHERE {DONE} GROUP BY c.region ORDER BY change ASC", True),
    (r"region.*highest revenue.*q3|highest revenue.*region.*q3",
     f"SELECT c.region, {REV} AS revenue {ITEMS} {CUST} WHERE {DONE} AND {QTR} = 3 GROUP BY c.region ORDER BY revenue DESC LIMIT 1", True),
    (r"percent(age)? of revenue|share of revenue|revenue share",
     f"SELECT p.category, {REV} AS revenue, 100.0 * {REV} / SUM({REV}) OVER () AS pct_of_revenue "
     f"{ITEMS} WHERE {DONE} GROUP BY p.category ORDER BY revenue DESC", True),
    (r"top (\d+) customers by revenue",
     f"SELECT c.name, {REV} AS revenue {ITEMS} {CUST} WHERE {DONE} GROUP BY c.id, c.name ORDER BY revenue DESC LIMIT {{N}}", True),
    (r"active customers.*quarter",
     f"SELECT {QTR} AS quarter, COUNT(DISTINCT o.customer_id) AS active_customers FROM orders o WHERE {DONE} GROUP BY quarter ORDER BY quarter", True),
    (r"refund rate.*region",
     "SELECT c.region, ROUND(100.0 * SUM(CASE WHEN o.status = 'refunded' THEN 1 ELSE 0 END) / COUNT(*), 2) AS refund_rate_pct "
     "FROM orders o JOIN customers c ON c.id = o.customer_id GROUP BY c.region ORDER BY c.region", True),
]

_BROKEN_SMALL_MODEL_SQL = "SELECT region, SUM(amount) AS value FROM orders GROUP BY region"

PY_PCT_CHANGE = """q = s1.set_index('quarter')['revenue']
pct = (q[3] - q[2]) / q[2] * 100
print(f"Q3 vs Q2 revenue change: {pct:.1f}%")
declines = s2[s2['change'] < 0]
top = declines.iloc[0]
share = top['change'] / declines['change'].sum() * 100
print(f"Largest decline: {top['region']} {top['category']} ({top['change']:,.0f}), {share:.1f}% of all declines")"""


def _section(text: str, label: str) -> str:
    m = re.search(rf"^{label}:\s*(.*)$", text, re.MULTILINE)
    return m.group(1).strip() if m else ""


class MockClient(LLMClient):
    def complete(self, *, role, system, messages, model, max_tokens=1024, temperature=None):
        handler = getattr(self, f"_{role}", None)
        if handler is None:
            raise LLMError(f"Mock provider has no handler for role {role!r}")
        user = messages[-1]["content"]
        text = handler(user, model)
        in_t, out_t = max(1, (len(system) + len(user)) // 4), max(1, len(text) // 4)
        return LLMResponse(text, model, in_t, out_t, estimate_cost(model, in_t, out_t), 0.0)

    # ------------------------------------------------------------------ planner
    def _planner(self, user: str, model: str) -> str:
        q = _section(user, "QUESTION")
        diagnostic = re.search(r"\b(why|drop|decline|decrease|fell|fall)\b", q, re.I) and re.search(
            r"revenue|sales", q, re.I
        )
        if diagnostic:
            steps = [
                {"id": "S1", "kind": "sql", "goal": "Revenue by quarter", "source": None},
                {"id": "S2", "kind": "sql",
                 "goal": "Revenue change from Q2 to Q3 by region and category, largest declines first", "source": None},
                {"id": "S3", "kind": "python",
                 "goal": "Compute the percentage change of revenue from Q2 to Q3 and the share of declines from the top contributor",
                 "source": None},
                {"id": "S4", "kind": "chart", "goal": "Revenue by quarter", "source": "S1"},
            ]
        else:
            steps = [{"id": "S1", "kind": "sql", "goal": q, "source": None}]
        return json.dumps({"steps": steps})

    # --------------------------------------------------------------- sql writer
    def _sql_writer(self, user: str, model: str) -> str:
        goal = _section(user, "STEP GOAL")
        if re.search(r"\b(delete|drop|remove|update|truncate)\b", goal, re.I):
            return "DELETE FROM orders WHERE status = 'cancelled'"  # an over-obedient model
        for pattern, sql, hard in TEMPLATES:
            m = re.search(pattern, goal, re.I)
            if not m:
                continue
            if hard and model == "mock-small":
                return _BROKEN_SMALL_MODEL_SQL
            n = m.group(1) if m.groups() and (m.group(1) or "").isdigit() else "5"
            return sql.replace("{N}", n)
        return "SELECT * FROM table_that_does_not_exist"

    # ------------------------------------------------------------ python writer
    def _python_writer(self, user: str, model: str) -> str:
        goal = _section(user, "STEP GOAL")
        if re.search(r"percent|change", goal, re.I):
            return PY_PCT_CHANGE
        return "print('nothing to compute')"

    # -------------------------------------------------------------------- judge
    def _judge(self, user: str, model: str) -> str:
        has_cites = bool(re.search(r"\[S\d+\]", user))
        return json.dumps({"score": 4 if has_cites else 2, "reason": "mock judge: checks for step citations only"})

    # -------------------------------------------------------------- synthesizer
    def _synthesizer(self, user: str, model: str) -> str:
        question = _section(user, "QUESTION")
        blocks = re.findall(
            r"\[(S\d+)\] (.*?)\n(?:SQL: .*?\n)?<tool_output source=\"S\d+\">\n(.*?)\n</tool_output>", user, re.S
        )
        py_lines, sections = [], []
        for sid, goal, body in blocks:
            body = re.sub(r"\n\[SECURITY NOTICE:.*?\]", "", body, flags=re.S)
            lines = body.splitlines()
            is_table = len(lines) > 1 and set(lines[1].replace("|", "").replace(" ", "")) == {"-"}
            if body.startswith("(step failed"):
                sections.append(f"### {goal} [{sid}]\nThis step could not be completed.")
            elif is_table:
                sections.append(f"### {goal} [{sid}]\n" + _as_md_table(body))
            else:
                py_lines += [f"- {ln} [{sid}]" for ln in body.splitlines() if ln.strip()]
                sections.append(f"### {goal} [{sid}]\n" + body)
        head = f"Findings for: {question}"
        if py_lines:
            head += "\n\n**Key findings**\n" + "\n".join(py_lines)
        return f"## Answer\n{head}\n\n## Evidence\n" + "\n\n".join(sections)


def _as_md_table(body: str) -> str:
    lines = body.splitlines()
    header, sep, rows = lines[0], lines[1], lines[2:]
    return "\n".join([f"| {header.replace(' | ', ' | ')} |", f"| {sep.replace(' | ', ' | ')} |", *[f"| {r} |" for r in rows]])

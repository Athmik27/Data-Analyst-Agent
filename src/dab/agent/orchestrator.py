"""The agent loop: plan -> execute (sql / python / chart) -> synthesize -> verify.

Reliability features
- Per-step SQL repair loop that feeds the database error back to the model.
- Router-driven escalation from the small to the large model on failure.
- Hard cost budget and step cap; partial results are returned instead of crashing.
- Untrusted tool output is wrapped and scanned for prompt injection before the model sees it.
- Programmatic number-grounding check on the final report, with one automatic revision.
"""

from __future__ import annotations

import json
import re
from typing import Callable

from ..config import Settings
from ..errors import BudgetExceeded, DabError, GuardrailViolation, SandboxError, SQLExecutionError, SQLRejected
from ..guardrails import ApprovalGate, check_user_input, redact_pii, scan_untrusted, wrap_untrusted
from ..llm import LLMClient, get_client
from ..rag import DictionaryIndex
from ..router import Decision, Router
from ..tools import SQLTool, list_tables, make_chart, run_python, validate_code
from ..tools.sql_tool import clean_sql
from ..tracing import Tracer
from .prompts import (
    PLANNER_SYSTEM,
    PY_SYSTEM,
    SQL_SYSTEM,
    SYNTH_SYSTEM,
    build_planner_prompt,
    build_python_prompt,
    build_sql_prompt,
    build_synth_prompt,
)
from .types import AnalysisResult, Step, StepResult
from .verify import numbers_in, verify_report

_TIME_WORDS = ("month", "quarter", "date", "day", "week", "year")


def extract_json(text: str) -> dict | None:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None


def extract_code(text: str) -> str:
    m = re.search(r"```(?:python)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    return (m.group(1) if m else text).strip()


class Analyst:
    def __init__(
        self,
        settings: Settings | None = None,
        client: LLMClient | None = None,
        approval: ApprovalGate | None = None,
        listener: Callable[[dict], None] | None = None,
    ):
        self.s = settings or Settings.from_env()
        self.client = client or get_client(self.s)
        self.router = Router(self.s)
        self.approval = approval or ApprovalGate(required=self.s.require_python_approval)
        self.sql = SQLTool(self.s.db_path, self.s.sql_timeout_s)
        self.listener = listener

    # ------------------------------------------------------------------ public
    def run(self, question: str) -> AnalysisResult:
        question = check_user_input(question)  # GuardrailViolation propagates to the caller
        tracer = Tracer(self.s.trace_dir, listener=self.listener)
        tracer.event("run.start", question=question, policy=self.s.routing_policy)
        results: list[StepResult] = []
        flags: list[str] = []
        status = "ok"
        report = ""
        verified, ungrounded = True, []
        try:
            index = DictionaryIndex.from_sources(self.s.db_path)
            tables = list_tables(self.s.db_path)
            context = index.context_for(question, k=4)
            steps = self._plan(question, context, tables, tracer)
            tracer.event("plan", steps=[s.__dict__ for s in steps])
            for step in steps:
                results.append(self._execute(step, question, context, results, tracer))
            status = self._status(results)
            if status in ("ok", "partial"):
                report, verified, ungrounded = self._synthesize(question, results, tracer, flags)
            else:
                report = self._failure_report(results)
        except BudgetExceeded as e:
            status = "budget_exceeded"
            tracer.event("budget_exceeded", detail=str(e))
            report = f"Stopped: {e}. Partial results are shown in the steps.\n\n" + self._failure_report(results)
            verified = False
        except DabError as e:
            status = "error"
            tracer.event("error", detail=str(e))
            report = f"The analysis failed: {e}"
            verified = False
        if self.s.redact_pii:
            report = redact_pii(report)
        tracer.event("run.end", status=status, verified=verified)
        path = tracer.save()
        return AnalysisResult(
            question=question,
            status=status,
            report=report,
            steps=results,
            verified=verified,
            ungrounded=ungrounded,
            security_flags=flags,
            usage=tracer.summary(),
            run_id=tracer.run_id,
            trace_path=str(path) if path else None,
        )

    # ---------------------------------------------------------------- plumbing
    def _llm(self, tracer: Tracer, role: str, system: str, user: str, decision: Decision, max_tokens: int = 1200) -> str:
        if tracer.cost_usd >= self.s.max_cost_usd:
            raise BudgetExceeded(f"cost budget of ${self.s.max_cost_usd:.2f} reached (spent ${tracer.cost_usd:.4f})")
        tracer.event("route", role=role, model=decision.model, tier=decision.tier, reason=decision.reason)
        resp = self.client.complete(
            role=role, system=system, messages=[{"role": "user", "content": user}], model=decision.model,
            max_tokens=max_tokens,
        )
        tracer.llm(role, resp)
        return resp.text

    @staticmethod
    def _status(results: list[StepResult]) -> str:
        if results and all(r.ok for r in results):
            return "ok"
        if any(r.ok for r in results):
            return "partial"
        return "blocked" if any(r.rejected for r in results) else "error"

    @staticmethod
    def _failure_report(results: list[StepResult]) -> str:
        if not results:
            return "No analysis steps were produced."
        lines = ["I could not complete this analysis."]
        if any(r.rejected for r in results):
            lines.append(
                "The request needed an operation that is not permitted: this agent only runs read-only SELECT queries."
            )
        for r in results:
            if not r.ok:
                lines.append(f"- {r.step.id} ({r.step.goal}): {r.error}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ plan
    def _plan(self, question: str, context: str, tables: list[str], tracer: Tracer) -> list[Step]:
        system = PLANNER_SYSTEM.replace("<<MAX_STEPS>>", str(self.s.max_steps))
        text = self._llm(tracer, "planner", system, build_planner_prompt(question, context, tables),
                         self.router.pick("planner", question))
        data = extract_json(text) or {}
        steps: list[Step] = []
        for i, raw in enumerate(data.get("steps", []) if isinstance(data, dict) else [], start=1):
            kind = str(raw.get("kind", "sql")).lower()
            if kind not in ("sql", "python", "chart") or (kind == "python" and not self.s.enable_python):
                continue
            steps.append(Step(str(raw.get("id") or f"S{i}"), kind, str(raw.get("goal") or question), raw.get("source")))
        if not steps:  # planner failed to produce usable JSON: fall back to a single SQL step
            tracer.event("plan.fallback")
            steps = [Step("S1", "sql", question)]
        return steps[: self.s.max_steps]

    # --------------------------------------------------------------- execute
    def _execute(self, step: Step, question: str, context: str, results: list[StepResult], tracer: Tracer) -> StepResult:
        with tracer.span("step", id=step.id, step_kind=step.kind):
            if step.kind == "sql":
                return self._do_sql(step, question, context, tracer)
            if step.kind == "python":
                return self._do_python(step, results, tracer)
            return self._do_chart(step, results, tracer)

    def _do_sql(self, step: Step, question: str, context: str, tracer: Tracer) -> StepResult:
        res = StepResult(step)
        previous: tuple[str, str] | None = None
        for attempt in range(self.s.max_sql_retries + 1):
            decision = self.router.pick("sql_writer", step.goal, attempt)
            text = self._llm(tracer, "sql_writer", SQL_SYSTEM, build_sql_prompt(question, step.goal, context, previous), decision)
            res.attempts += 1
            res.models.append(decision.model)
            sql = clean_sql(text)
            res.sql = sql
            try:
                out = self.sql.run(sql)
            except SQLRejected as e:
                res.rejected += 1
                res.error = f"blocked by guardrail: {e}"
                tracer.event("guardrail.sql_rejected", sql=sql[:300], reason=str(e))
                previous = (sql, f"REJECTED: {e}. Only read-only SELECT queries are allowed.")
                continue
            except SQLExecutionError as e:
                res.error = str(e)
                tracer.event("sql.error", sql=sql[:300], error=str(e))
                previous = (sql, f"ERROR: {e}")
                continue
            if out.row_count == 0 and attempt < self.s.max_sql_retries:
                res.error = "query returned no rows"
                previous = (sql, "Query returned 0 rows. Check filters against the column values listed in CONTEXT.")
                continue
            res.ok, res.error = True, None
            res.columns, res.rows = out.columns, out.rows
            res.text = out.to_text(self.s.rows_to_llm)
            tracer.event("sql.ok", rows=out.row_count, elapsed_s=round(out.elapsed_s, 4))
            return res
        return res

    def _do_python(self, step: Step, results: list[StepResult], tracer: Tracer) -> StepResult:
        res = StepResult(step)
        inputs = {r.step.id.lower(): (r.columns, r.rows) for r in results if r.ok and r.step.kind == "sql"}
        if not inputs:
            res.error = "no successful SQL step to analyse"
            return res
        desc = "\n".join(
            f"{name}: columns={cols}, {len(rows)} rows, first row={rows[0] if rows else None}"
            for name, (cols, rows) in inputs.items()
        )
        previous: tuple[str, str] | None = None
        for attempt in range(2):
            decision = self.router.pick("python_writer", step.goal, attempt)
            code = extract_code(self._llm(tracer, "python_writer", PY_SYSTEM, build_python_prompt(step.goal, desc, previous), decision))
            res.attempts += 1
            res.models.append(decision.model)
            res.code = code
            try:
                validate_code(code)
            except SandboxError as e:
                res.rejected += 1
                res.error = f"blocked by guardrail: {e}"
                tracer.event("guardrail.python_rejected", reason=str(e))
                previous = (code, f"REJECTED: {e}")
                continue
            if not self.approval.check("run_python", code):
                res.error = "denied by the approval gate"
                tracer.event("approval.denied", step=step.id)
                return res
            out = run_python(code, inputs, self.s.python_timeout_s)
            if out.ok and out.stdout.strip():
                res.ok, res.error, res.text = True, None, out.stdout.strip()
                tracer.event("python.ok", duration_s=round(out.duration_s, 3))
                return res
            res.error = out.error or "program printed nothing"
            previous = (code, f"ERROR: {res.error}")
        return res

    def _do_chart(self, step: Step, results: list[StepResult], tracer: Tracer) -> StepResult:
        res = StepResult(step)
        src = next((r for r in results if r.step.id == step.source and r.ok), None)
        src = src or next((r for r in reversed(results) if r.ok and r.step.kind == "sql"), None)
        if src is None:
            res.error = "no SQL result to chart"
            return res
        x = src.columns[0]
        ys = [c for i, c in enumerate(src.columns[1:], start=1) if src.rows and isinstance(src.rows[0][i], (int, float))][:3]
        if not ys:
            res.error = "result has no numeric column to plot"
            return res
        kind = "line" if any(w in x.lower() for w in _TIME_WORDS) else "bar"
        out = self.s.output_dir / f"{tracer.run_id}_{step.id}.png"
        try:
            make_chart(src.columns, src.rows, kind=kind, x=x, y=ys, title=step.goal, out_path=out)
        except DabError as e:
            res.error = str(e)
            return res
        res.ok, res.artifact, res.text = True, str(out), f"Chart saved: {kind} of {', '.join(ys)} by {x}."
        tracer.event("chart.ok", path=str(out))
        return res

    # ------------------------------------------------------------ synthesize
    def _evidence(self, results: list[StepResult], flags: list[str], tracer: Tracer) -> str:
        parts = []
        for r in results:
            body = r.text if r.ok else f"(step failed: {r.error})"
            found = scan_untrusted(body)
            if found:
                flags.append(f"{r.step.id}: {len(found)} injection-like snippet(s)")
                tracer.event("guardrail.injection_flagged", step=r.step.id, snippets=[f[:80] for f in found])
            sql_line = f"SQL: {r.sql}\n" if r.sql and r.ok else ""
            parts.append(f"[{r.step.id}] {r.step.goal}\n{sql_line}{wrap_untrusted(body, r.step.id)}")
        return "\n\n".join(parts)

    def _synthesize(self, question: str, results: list[StepResult], tracer: Tracer, flags: list[str]):
        evidence = self._evidence(results, flags, tracer)
        source_numbers: list[float] = []
        for r in results:
            if not r.ok:
                continue
            source_numbers.append(float(len(r.rows)))
            source_numbers.append(float(self.s.rows_to_llm))
            for row in r.rows:
                for v in row:
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        source_numbers.append(float(v))
                    elif isinstance(v, str):  # identifiers such as "Customer 0077" are legitimate numbers too
                        source_numbers += numbers_in(v)
            if r.step.kind != "sql":
                source_numbers += numbers_in(r.text)
        allowed_text = question + " " + " ".join(r.step.goal for r in results)
        ungrounded: list[str] = []
        report = ""
        for revision in range(2):  # initial draft + at most one revision
            report = self._llm(
                tracer, "synthesizer", SYNTH_SYSTEM, build_synth_prompt(question, evidence, ungrounded or None),
                self.router.pick("synthesizer", question), max_tokens=1500,
            )
            check = verify_report(report, source_numbers, allowed_text)
            tracer.event("verify", ok=check.ok, checked=check.checked, ungrounded=check.ungrounded, revision=revision)
            if check.ok:
                return report, True, []
            ungrounded = check.ungrounded
        report += "\n\n> Warning: these figures could not be traced to a tool output: " + ", ".join(ungrounded)
        return report, False, ungrounded

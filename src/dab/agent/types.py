"""Data classes shared by the agent, API, evals and UI."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Step:
    id: str
    kind: str  # sql | python | chart
    goal: str
    source: str | None = None  # chart steps: which sql step to plot


@dataclass
class StepResult:
    step: Step
    ok: bool = False
    sql: str | None = None
    code: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    text: str = ""  # what the model sees: a table or program output
    error: str | None = None
    attempts: int = 0
    rejected: int = 0  # how many attempts were blocked by a guardrail
    models: list[str] = field(default_factory=list)
    artifact: str | None = None  # chart PNG path

    @property
    def escalated(self) -> bool:
        return len(set(self.models)) > 1

    def to_dict(self) -> dict:
        return {
            "id": self.step.id,
            "kind": self.step.kind,
            "goal": self.step.goal,
            "ok": self.ok,
            "sql": self.sql,
            "code": self.code,
            "columns": self.columns,
            "rows": [list(r) for r in self.rows[:200]],
            "text": self.text,
            "error": self.error,
            "attempts": self.attempts,
            "rejected": self.rejected,
            "models": self.models,
            "escalated": self.escalated,
            "artifact": self.artifact,
        }


@dataclass
class AnalysisResult:
    question: str
    status: str  # ok | partial | blocked | error | budget_exceeded
    report: str
    steps: list[StepResult]
    verified: bool
    ungrounded: list[str]
    security_flags: list[str]
    usage: dict
    run_id: str
    trace_path: str | None = None

    @property
    def escalations(self) -> int:
        return sum(1 for s in self.steps if s.escalated)

    @property
    def charts(self) -> list[str]:
        return [s.artifact for s in self.steps if s.artifact]

    def final_sql_step(self) -> StepResult | None:
        for s in reversed(self.steps):
            if s.ok and s.step.kind == "sql":
                return s
        return None

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "question": self.question,
            "status": self.status,
            "report": self.report,
            "verified": self.verified,
            "ungrounded_numbers": self.ungrounded,
            "security_flags": self.security_flags,
            "escalations": self.escalations,
            "charts": self.charts,
            "steps": [s.to_dict() for s in self.steps],
            "usage": self.usage,
            "trace_path": self.trace_path,
        }

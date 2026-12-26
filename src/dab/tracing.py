"""Lightweight tracing: every LLM call and tool call becomes an event, saved as JSONL.

The event shape is deliberately flat so it can be shipped to Langfuse, OpenTelemetry or
any log pipeline later without changing call sites.
"""

from __future__ import annotations

import json
import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from .llm.base import LLMResponse


class Tracer:
    def __init__(
        self,
        trace_dir: Path | None = None,
        run_id: str | None = None,
        listener: Callable[[dict], None] | None = None,
    ):
        self.listener = listener  # live progress hook (used by the UI)
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self.trace_dir = Path(trace_dir) if trace_dir else None
        self.events: list[dict] = []
        self._t0 = time.perf_counter()
        self.cost_usd = 0.0
        self.input_tokens = 0
        self.output_tokens = 0
        self.llm_calls = 0
        self.by_model: dict[str, dict] = defaultdict(lambda: {"calls": 0, "cost_usd": 0.0})

    def event(self, kind: str, /, **data) -> None:
        ev = {"t": round(time.perf_counter() - self._t0, 4), "kind": kind, **data}
        self.events.append(ev)
        if self.listener:
            self.listener(ev)

    def llm(self, role: str, resp: LLMResponse) -> None:
        self.llm_calls += 1
        self.cost_usd += resp.cost_usd
        self.input_tokens += resp.input_tokens
        self.output_tokens += resp.output_tokens
        m = self.by_model[resp.model]
        m["calls"] += 1
        m["cost_usd"] += resp.cost_usd
        self.event(
            "llm",
            role=role,
            model=resp.model,
            input_tokens=resp.input_tokens,
            output_tokens=resp.output_tokens,
            cost_usd=round(resp.cost_usd, 6),
            latency_s=round(resp.latency_s, 4),
        )

    @contextmanager
    def span(self, name: str, **data):
        start = time.perf_counter()
        self.event(f"{name}.start", **data)
        try:
            yield
        except Exception as e:
            self.event(f"{name}.error", error=f"{type(e).__name__}: {e}")
            raise
        finally:
            self.event(f"{name}.end", duration_s=round(time.perf_counter() - start, 4))

    @property
    def elapsed_s(self) -> float:
        return time.perf_counter() - self._t0

    def summary(self) -> dict:
        return {
            "run_id": self.run_id,
            "llm_calls": self.llm_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "latency_s": round(self.elapsed_s, 3),
            "by_model": {k: dict(v) for k, v in self.by_model.items()},
        }

    def save(self) -> Path | None:
        if not self.trace_dir:
            return None
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        path = self.trace_dir / f"{self.run_id}.jsonl"
        with path.open("w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "summary", **self.summary()}) + "\n")
            for e in self.events:
                f.write(json.dumps(e, default=str) + "\n")
        return path

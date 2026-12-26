"""Cost-aware model routing.

Policies
- always_small / always_large : baselines for A/B comparison in the eval harness.
- heuristic : score the question's complexity up front; hard questions go to the large model.
- cascade   : try the small model first, escalate to the large model only after a failure.
              Planning and report writing always use the large model because they are
              low-volume and quality-critical.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .config import Settings

_HARD_SIGNALS = [
    r"\bwhy\b",
    r"\bcompare|versus|\bvs\.?\b",
    r"\bgrowth|year[- ]over[- ]year|\byoy\b|\bchange\b|\bdrop|\bdecline",
    r"\bpercent|\bshare of\b|\bratio\b|\bmargin\b",
    r"\brank|\btop \d+|\bbottom \d+",
    r"\bby\b.+\band\b.+",  # grouping by two dimensions
    r"\bcohort|\bretention|\brunning total|\bmoving average",
    r"\bper (customer|order|region|segment|category)\b",
]
_HARD_RE = [re.compile(p, re.IGNORECASE) for p in _HARD_SIGNALS]

# Roles that always get the large model under cascade/heuristic.
_QUALITY_CRITICAL = {"planner", "synthesizer"}


def complexity_score(question: str) -> int:
    score = sum(1 for r in _HARD_RE if r.search(question))
    if len(question.split()) > 25:
        score += 1
    return score


@dataclass(frozen=True)
class Decision:
    model: str
    tier: str  # "small" | "large"
    reason: str


class Router:
    def __init__(self, settings: Settings):
        self.s = settings

    def _d(self, tier: str, reason: str) -> Decision:
        return Decision(self.s.small_model if tier == "small" else self.s.large_model, tier, reason)

    def pick(self, role: str, question: str = "", attempt: int = 0) -> Decision:
        policy = self.s.routing_policy
        if policy == "always_small":
            return self._d("small", "policy=always_small")
        if policy == "always_large":
            return self._d("large", "policy=always_large")
        if role in _QUALITY_CRITICAL:
            return self._d("large", f"{role} is quality-critical")
        if role == "verifier":
            return self._d("small", "verification is mostly programmatic")
        if attempt > 0:
            return self._d("large", f"escalated after {attempt} failed attempt(s)")
        if policy == "heuristic":
            score = complexity_score(question)
            if score >= 2:
                return self._d("large", f"complexity score {score} >= 2")
            return self._d("small", f"complexity score {score} < 2")
        return self._d("small", "cascade: try small model first")

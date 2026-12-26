"""Provider-agnostic LLM interface plus cost accounting."""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

# USD per 1M tokens (input, output). These are PLACEHOLDERS used for relative cost
# comparisons between routing policies. Set DAB_PRICING_JSON to your real contract
# prices, e.g. '{"claude-sonnet-5-5": [3.0, 15.0]}'. Local models cost 0.
DEFAULT_PRICING: dict[str, tuple[float, float]] = {
    "mock-small": (0.25, 1.25),
    "mock-large": (3.00, 15.00),
    "claude-haiku-5-5": (1.00, 5.00),
    "claude-sonnet-5-5": (3.00, 15.00),
    "claude-opus-5-5": (5.00, 25.00),
}
FALLBACK_PRICE = (3.00, 15.00)


def _pricing() -> dict[str, tuple[float, float]]:
    table = dict(DEFAULT_PRICING)
    raw = os.environ.get("DAB_PRICING_JSON")
    if raw:
        for model, pair in json.loads(raw).items():
            table[model] = (float(pair[0]), float(pair[1]))
    return table


def estimate_cost(model: str, input_tokens: int, output_tokens: int, local: bool = False) -> float:
    if local:
        return 0.0
    p_in, p_out = _pricing().get(model, FALLBACK_PRICE)
    return (input_tokens * p_in + output_tokens * p_out) / 1_000_000


@dataclass
class LLMResponse:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_s: float = 0.0


class LLMClient(ABC):
    """Every provider implements one method. `role` is a label such as 'planner' or
    'sql_writer'. Real providers ignore it (it is only logged); the mock uses it."""

    @abstractmethod
    def complete(
        self,
        *,
        role: str,
        system: str,
        messages: list[dict],
        model: str,
        max_tokens: int = 1024,
        temperature: float | None = None,
    ) -> LLMResponse: ...

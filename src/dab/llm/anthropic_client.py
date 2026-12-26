"""Claude API client (needs `pip install anthropic` and ANTHROPIC_API_KEY)."""

from __future__ import annotations

import time

from ..errors import LLMError
from .base import LLMClient, LLMResponse, estimate_cost


class AnthropicClient(LLMClient):
    def __init__(self, api_key: str | None = None):
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover
            raise LLMError("Install the Claude SDK: pip install anthropic") from e
        self._anthropic = anthropic
        self._client = anthropic.Anthropic(api_key=api_key)  # falls back to ANTHROPIC_API_KEY

    def complete(self, *, role, system, messages, model, max_tokens=1024, temperature=None):
        kwargs = dict(model=model, max_tokens=max_tokens, system=system, messages=messages)
        if temperature is not None:  # omitted by default: not every model accepts it
            kwargs["temperature"] = temperature
        t0 = time.perf_counter()
        try:
            resp = self._client.messages.create(**kwargs)
        except Exception as e:  # network, auth, rate limit, bad model name
            raise LLMError(f"Anthropic call failed for {model}: {e}") from e
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        in_t, out_t = resp.usage.input_tokens, resp.usage.output_tokens
        return LLMResponse(
            text=text,
            model=model,
            input_tokens=in_t,
            output_tokens=out_t,
            cost_usd=estimate_cost(model, in_t, out_t),
            latency_s=time.perf_counter() - t0,
        )

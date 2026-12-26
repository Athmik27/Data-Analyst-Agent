"""Local open-weight models through Ollama (Llama, Qwen, Mistral, ...). Cost is 0."""

from __future__ import annotations

import time

import httpx

from ..errors import LLMError
from .base import LLMClient, LLMResponse


class OllamaClient(LLMClient):
    def __init__(self, base_url: str = "http://localhost:11434", timeout: float = 120.0):
        self._url = base_url.rstrip("/")
        self._timeout = timeout

    def complete(self, *, role, system, messages, model, max_tokens=1024, temperature=None):
        options = {"num_predict": max_tokens}
        if temperature is not None:
            options["temperature"] = temperature
        payload = {
            "model": model,
            "stream": False,
            "messages": [{"role": "system", "content": system}, *messages],
            "options": options,
        }
        t0 = time.perf_counter()
        try:
            r = httpx.post(f"{self._url}/api/chat", json=payload, timeout=self._timeout)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            raise LLMError(f"Ollama call failed for {model}: {e}") from e
        return LLMResponse(
            text=data["message"]["content"],
            model=model,
            input_tokens=int(data.get("prompt_eval_count", 0)),
            output_tokens=int(data.get("eval_count", 0)),
            cost_usd=0.0,
            latency_s=time.perf_counter() - t0,
        )

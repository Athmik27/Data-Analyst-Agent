"""Optional LLM-as-judge for free-text reports (use with a real provider: --judge)."""

from __future__ import annotations

import json
import re

from dab.llm import LLMClient

JUDGE_SYSTEM = """ROLE: judge
You grade a data analyst's report. Score 1-5 for: answers the question, evidence is cited,
no unsupported claims, clear for an executive. Return ONLY JSON: {"score": <1-5>, "reason": "<one sentence>"}"""


def judge_report(client: LLMClient, model: str, question: str, report: str) -> dict:
    resp = client.complete(
        role="judge",
        system=JUDGE_SYSTEM,
        messages=[{"role": "user", "content": f"QUESTION: {question}\n\nREPORT:\n{report}"}],
        model=model,
        max_tokens=300,
    )
    m = re.search(r"\{.*\}", resp.text, re.DOTALL)
    try:
        data = json.loads(m.group(0)) if m else {}
        score = int(data.get("score", 0))
    except (ValueError, TypeError):
        return {"score": 0, "reason": "unparseable judge output", "cost_usd": resp.cost_usd}
    return {"score": max(0, min(5, score)), "reason": str(data.get("reason", "")), "cost_usd": resp.cost_usd}

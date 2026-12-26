"""Central configuration. Everything is overridable through environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

# Runtime files (database, charts, traces) live under DAB_HOME, default ./var in the current directory.
VAR = Path(os.environ.get("DAB_HOME", Path.cwd() / "var"))

ROUTING_POLICIES = ("cascade", "heuristic", "always_small", "always_large")


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # --- model layer -------------------------------------------------------
    provider: str = "mock"  # mock | anthropic | ollama
    small_model: str = "mock-small"
    large_model: str = "mock-large"
    routing_policy: str = "cascade"  # see ROUTING_POLICIES
    ollama_url: str = "http://localhost:11434"

    # --- data --------------------------------------------------------------
    db_path: Path = VAR / "sample.db"
    output_dir: Path = VAR / "outputs"
    trace_dir: Path = VAR / "traces"

    # --- budgets and limits -----------------------------------------------
    max_steps: int = 8
    max_sql_retries: int = 2
    max_cost_usd: float = 0.50
    rows_to_llm: int = 40
    sql_timeout_s: float = 5.0
    python_timeout_s: float = 10.0

    # --- safety ------------------------------------------------------------
    enable_python: bool = True
    require_python_approval: bool = False
    redact_pii: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        d = cls()
        provider = os.environ.get("DAB_PROVIDER", d.provider)
        small_default, large_default = {
            "anthropic": ("claude-haiku-5-5", "claude-sonnet-5-5"),
            "ollama": ("qwen2.5:7b", "qwen2.5:32b"),
        }.get(provider, (d.small_model, d.large_model))
        policy = os.environ.get("DAB_ROUTING_POLICY", d.routing_policy)
        if policy not in ROUTING_POLICIES:
            raise ValueError(f"DAB_ROUTING_POLICY must be one of {ROUTING_POLICIES}, got {policy!r}")
        return cls(
            provider=provider,
            small_model=os.environ.get("DAB_SMALL_MODEL", small_default),
            large_model=os.environ.get("DAB_LARGE_MODEL", large_default),
            routing_policy=policy,
            ollama_url=os.environ.get("OLLAMA_URL", d.ollama_url),
            db_path=Path(os.environ.get("DAB_DB_PATH", d.db_path)),
            output_dir=Path(os.environ.get("DAB_OUTPUT_DIR", d.output_dir)),
            trace_dir=Path(os.environ.get("DAB_TRACE_DIR", d.trace_dir)),
            max_steps=int(os.environ.get("DAB_MAX_STEPS", d.max_steps)),
            max_sql_retries=int(os.environ.get("DAB_MAX_SQL_RETRIES", d.max_sql_retries)),
            max_cost_usd=float(os.environ.get("DAB_MAX_COST_USD", d.max_cost_usd)),
            rows_to_llm=int(os.environ.get("DAB_ROWS_TO_LLM", d.rows_to_llm)),
            sql_timeout_s=float(os.environ.get("DAB_SQL_TIMEOUT_S", d.sql_timeout_s)),
            python_timeout_s=float(os.environ.get("DAB_PYTHON_TIMEOUT_S", d.python_timeout_s)),
            enable_python=_bool("DAB_ENABLE_PYTHON", d.enable_python),
            require_python_approval=_bool("DAB_REQUIRE_PYTHON_APPROVAL", d.require_python_approval),
            redact_pii=_bool("DAB_REDACT_PII", d.redact_pii),
        )

    def with_(self, **changes) -> "Settings":
        return replace(self, **changes)

"""Exception hierarchy. Everything the agent can raise on purpose derives from DabError."""


class DabError(Exception):
    """Base class for all expected errors."""


class GuardrailViolation(DabError):
    """A safety rule blocked an input, tool call, or output."""


class SQLRejected(GuardrailViolation):
    """SQL failed validation (not read-only, wrong table, multiple statements, ...)."""


class SQLExecutionError(DabError):
    """SQL was allowed but failed to run (bad column, timeout, ...). The agent can repair it."""


class SandboxError(DabError):
    """Python sandbox refused or failed to run code."""


class BudgetExceeded(DabError):
    """The run hit its cost or step budget."""


class LLMError(DabError):
    """The model provider failed (network, auth, malformed response)."""

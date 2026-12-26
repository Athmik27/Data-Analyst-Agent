"""Best-effort Python sandbox for model-written analysis code.

IMPORTANT: this is defence in depth, NOT a security boundary. An AST allow-list plus
restricted builtins, a subprocess with CPU/memory/file-size limits and a wall-clock
timeout stop accidents and casual abuse. For untrusted multi-tenant production use,
run this worker inside a container with `--network none` and a read-only filesystem
(see docker-compose.yml) or a hosted sandbox such as E2B.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from ..errors import SandboxError

ALLOWED_IMPORTS = {"pandas", "numpy", "math", "statistics", "json", "datetime", "collections", "itertools", "re"}
BLOCKED_NAMES = {
    "open", "exec", "eval", "compile", "__import__", "input", "breakpoint", "globals", "locals",
    "vars", "getattr", "setattr", "delattr", "help", "exit", "quit", "memoryview", "type",
}
BLOCKED_ATTRS = {
    "read_csv", "read_json", "read_pickle", "read_excel", "read_parquet", "read_sql", "read_table",
    "to_csv", "to_pickle", "to_excel", "to_parquet", "to_sql", "to_hdf", "to_json", "to_feather",
    "savetxt", "loadtxt", "genfromtxt", "fromfile", "tofile", "load", "save", "savez", "system",
    "popen", "eval", "query",
}
MAX_OUTPUT_CHARS = 8000

_RUNNER = r'''
import builtins, json, sys, io, contextlib
ALLOWED = set(json.loads(sys.argv[2]))
real_import = builtins.__import__

def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name.split(".")[0] not in ALLOWED:
        raise ImportError(f"import of {name!r} is not allowed")
    return real_import(name, globals, locals, fromlist, level)

SAFE = {n: getattr(builtins, n) for n in (
    "abs all any bool dict divmod enumerate filter float format int isinstance len list map max min "
    "pow print range repr reversed round set slice sorted str sum tuple zip "
    "Exception ValueError KeyError TypeError ZeroDivisionError IndexError StopIteration True False None"
).split() if hasattr(builtins, n)}
SAFE["__import__"] = guarded_import

import pandas as pd, numpy as np
pd.set_option("display.width", 200); pd.set_option("display.max_columns", 30)
inputs = json.load(open("inputs.json"))
env = {"__builtins__": SAFE, "pd": pd, "np": np}
for name, tbl in inputs.items():
    env[name] = pd.DataFrame(tbl["rows"], columns=tbl["columns"])
code = open("user_code.py").read()
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    exec(compile(code, "<analysis>", "exec"), env)
sys.stdout.write(buf.getvalue())
'''


@dataclass
class SandboxResult:
    ok: bool
    stdout: str
    error: str = ""
    duration_s: float = 0.0


def validate_code(code: str) -> None:
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise SandboxError(f"Syntax error: {e}") from e
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    raise SandboxError(f"Import not allowed: {a.name}")
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED_IMPORTS:
                raise SandboxError(f"Import not allowed: {node.module}")
        elif isinstance(node, ast.Name):
            if node.id in BLOCKED_NAMES:
                raise SandboxError(f"Name not allowed: {node.id}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") or node.attr in BLOCKED_ATTRS:
                raise SandboxError(f"Attribute not allowed: {node.attr}")


def _limits():  # pragma: no cover - runs in the child process
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
    resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    resource.setrlimit(resource.RLIMIT_FSIZE, (5 * 1024**2, 5 * 1024**2))


def run_python(code: str, inputs: dict[str, tuple[list[str], list[tuple]]], timeout_s: float = 10.0) -> SandboxResult:
    """Run `code` with each input available as a pandas DataFrame (named s1, s2, ...)."""
    validate_code(code)
    payload = {k: {"columns": cols, "rows": [list(r) for r in rows]} for k, (cols, rows) in inputs.items()}
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="dab_sbx_") as tmp:
        tmp_path = Path(tmp)
        (tmp_path / "inputs.json").write_text(json.dumps(payload, default=str))
        (tmp_path / "user_code.py").write_text(code)
        (tmp_path / "runner.py").write_text(_RUNNER)
        kwargs = {"preexec_fn": _limits} if sys.platform != "win32" else {}
        try:
            proc = subprocess.run(
                [sys.executable, "-I", "runner.py", "x", json.dumps(sorted(ALLOWED_IMPORTS))],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env={"PATH": "/usr/bin:/bin", "PYTHONHASHSEED": "0", "OMP_NUM_THREADS": "1"},
                **kwargs,
            )
        except subprocess.TimeoutExpired:
            return SandboxResult(False, "", f"Timed out after {timeout_s}s.", time.perf_counter() - t0)
    dur = time.perf_counter() - t0
    if proc.returncode != 0:
        err = (proc.stderr or "").strip().splitlines()
        return SandboxResult(False, proc.stdout[:MAX_OUTPUT_CHARS], err[-1] if err else "Unknown error", dur)
    return SandboxResult(True, proc.stdout[:MAX_OUTPUT_CHARS], "", dur)

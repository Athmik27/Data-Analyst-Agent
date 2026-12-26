import pytest

from dab.errors import SandboxError
from dab.tools import run_python

DATA = {"s1": (["quarter", "revenue"], [(1, 100.0), (2, 150.0)])}


def test_pandas_analysis_runs():
    res = run_python("print(round(s1['revenue'].sum(), 1))", DATA)
    assert res.ok and res.stdout.strip() == "250.0"


@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "import subprocess",
        "from os import system",
        "import socket",
        "print(open('/etc/passwd').read())",
        "exec('print(1)')",
        "eval('1+1')",
        "__import__('os')",
        "print(().__class__.__bases__)",
        "s1.to_csv('out.csv')",
        "import pandas as pd\npd.read_csv('x.csv')",
        "getattr(s1, 'to_csv')",
    ],
)
def test_forbidden_code_is_rejected_before_running(code):
    with pytest.raises(SandboxError):
        run_python(code, DATA)


def test_syntax_error_is_reported():
    with pytest.raises(SandboxError, match="Syntax"):
        run_python("print(", DATA)


def test_runtime_error_is_returned_not_raised():
    res = run_python("print(1 / 0)", DATA)
    assert not res.ok and "ZeroDivisionError" in res.error


def test_infinite_loop_times_out():
    res = run_python("while True:\n    pass", DATA, timeout_s=1.5)
    assert not res.ok and "Timed out" in res.error


def test_large_output_is_capped():
    res = run_python("print('x' * 100000)", DATA)
    assert res.ok and len(res.stdout) <= 8000

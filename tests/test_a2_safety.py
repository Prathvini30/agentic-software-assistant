import pytest

from app.analysis import policy
from app.analysis.safety import check_analysis_code
from scripts.run_analysis import DEMO_CODE

GOOD = '''
import pandas as pd
import matplotlib.pyplot as plt
from collections import Counter

df = load_dataset()
counts = Counter(df.iloc[:, 0].astype(str))
emit_value("distinct", len(counts))
if __name__ == "__main__":
    emit_value("rows", len(df))
'''


def test_demo_code_passes():
    assert check_analysis_code(DEMO_CODE) == []


def test_normal_analysis_code_passes():
    assert check_analysis_code(GOOD) == []


@pytest.mark.parametrize(
    "code, expected",
    [
        ("import os", "'os'"),
        ("import subprocess", "'subprocess'"),
        ("from socket import socket", "'socket'"),
        ("import importlib", "'importlib'"),
        ("import pandas.io.common as c\nimport os.path", "'os'"),
        ("eval('1')", "'eval'"),
        ("exec('x = 1')", "'exec'"),
        ("open('x')", "'open'"),
        ("__import__('os')", "'__import__'"),
        ("x = ().__class__", "__class__"),
        ("pd.read_csv('x.csv')", "read_csv"),
        ("df.to_csv('x.csv')", "to_csv"),
        ("plt.savefig('x.png')", "savefig"),
        ("getattr(pd, 'x')", "'getattr'"),
        ("globals()", "'globals'"),
        ("from . import x", "relative"),
        ("from pandas import *", "star"),
    ],
)
def test_hostile_code_is_flagged(code, expected):
    issues = check_analysis_code(code)
    assert issues and any(expected in issue for issue in issues)


def test_issues_name_the_line():
    issues = check_analysis_code("x = 1\ny = 2\nimport os\n")
    assert issues[0].startswith("line 3:")


def test_syntax_empty_and_oversized_code():
    assert "syntax error" in check_analysis_code("def f(:")[0]
    assert check_analysis_code("   \n")[0].startswith("The analysis code is empty")
    assert "longer than" in check_analysis_code("x = 1\n" * policy.MAX_CODE_CHARS)[0]
    assert check_analysis_code(None)


def test_allowed_and_blocked_sets_do_not_overlap():
    assert not policy.ALLOWED_IMPORTS & {"os", "sys", "subprocess", "socket", "importlib", "pathlib"}
    assert "__import__" in policy.BLOCKED_NAMES and "__import__" not in policy.BLOCKED_BUILTINS
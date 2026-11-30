"""LEDGER's generated example checks cannot be satisfied by an object that equals anything."""

import runpy
import sys
from pathlib import Path
from uuid import UUID

import pytest

from aether.agents.ledger.examples import plan_checks, render_checks

RUN_ID = UUID("abcdef01-2345-4678-9abc-def012345678")
CRITERIA = ["converts 'HTTPServerError' to 'http_server_error'"]
MODULE = "t106_snake_impl"
ALWAYS_EQUAL = """
class _Anything:
    def __eq__(self, other):
        return True


def to_snake_case(name):
    return _Anything()
"""
STR_SUBCLASS = """
class _Anything(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


def to_snake_case(name):
    return _Anything("wrong")
"""
CORRECT = """
def to_snake_case(name):
    return "http_server_error"
"""


def _run_check(tmp_path: Path, monkeypatch, implementation: str) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, MODULE, raising=False)
    (tmp_path / f"{MODULE}.py").write_text(implementation)
    sources = {
        "test_x.py": f"from {MODULE} import to_snake_case\ndef test_x():\n    to_snake_case('A')\n"
    }
    plan = plan_checks(RUN_ID, CRITERIA, sources)
    path = tmp_path / plan.path
    path.parent.mkdir(parents=True)
    path.write_text(render_checks(plan, CRITERIA))
    [check] = plan.checks
    try:
        runpy.run_path(str(path))[check.test_name]()
    finally:
        sys.modules.pop(MODULE, None)


@pytest.mark.parametrize("implementation", [ALWAYS_EQUAL, STR_SUBCLASS])
def test_result_that_claims_equality_fails_the_check(tmp_path, monkeypatch, implementation):
    with pytest.raises(AssertionError):
        _run_check(tmp_path, monkeypatch, implementation)


def test_exact_string_result_passes_the_check(tmp_path, monkeypatch):
    _run_check(tmp_path, monkeypatch, CORRECT)

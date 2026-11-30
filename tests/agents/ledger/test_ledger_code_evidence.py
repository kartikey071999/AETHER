"""LEDGER ties acceptance criteria to executed tests by reading the tests' own code."""

from aether.agents.ledger.workflow import (
    criterion_literals,
    evaluate_criteria,
    executed_test_bodies,
    executed_test_files,
)
from aether.communication.contracts import TestCaseResult
from aether.storage.models import ResultOutcome

SOURCE = '''
import unittest
from snake_case import to_snake_case


class SnakeCaseTests(unittest.TestCase):
    def test_required_conversions(self):
        self.assertEqual(to_snake_case("HTTPServerError"), "http_server_error")
        self.assertEqual(to_snake_case("Hello World"), "hello_world")

    def test_idempotent(self):
        """Leaves names that are already snake_case unchanged."""
        self.assertEqual(to_snake_case("already_snake"), "already_snake")


def test_unrelated():
    assert True
'''
CRITERIA = [
    "converts 'HTTPServerError' to 'http_server_error'",
    "converts 'Hello World' to 'hello_world'",
    "leaves names that are already snake_case unchanged",
    "converts 'kebab-case' to 'kebab_case'",
]


def case(name: str, outcome: ResultOutcome = ResultOutcome.PASSED) -> TestCaseResult:
    return TestCaseResult(name=name, outcome=outcome)


def test_quoted_values_are_the_criterion_literals() -> None:
    assert criterion_literals(CRITERIA[0]) == ("HTTPServerError", "http_server_error")
    assert criterion_literals(CRITERIA[2]) == ()


def test_criteria_are_proven_by_test_code_or_docstring_only() -> None:
    cases = [
        case("test_snake_case.py::SnakeCaseTests::test_required_conversions"),
        case("test_snake_case.py::SnakeCaseTests::test_idempotent"),
        case("test_snake_case.py::test_unrelated"),
    ]
    bodies = executed_test_bodies({"test_snake_case.py": SOURCE}, cases)
    results = evaluate_criteria(CRITERIA, cases, None, bodies)
    passed = {result.criterion: result.passed for result in results}
    assert passed == {CRITERIA[0]: True, CRITERIA[1]: True, CRITERIA[2]: True, CRITERIA[3]: False}
    assert results[0].tests == ("test_snake_case.py::SnakeCaseTests::test_required_conversions",)
    assert results[0].evidence.startswith("test code match")


def test_a_failing_test_fails_the_criterion_it_proves() -> None:
    cases = [
        case("test_snake_case.py::SnakeCaseTests::test_required_conversions", ResultOutcome.FAILED)
    ]
    bodies = executed_test_bodies({"test_snake_case.py": SOURCE}, cases)
    [first, *_] = evaluate_criteria(CRITERIA[:1], cases, None, bodies)
    assert not first.passed and first.failed


def test_only_relative_python_files_are_read() -> None:
    cases = [
        case("tests/test_a.py::test_x"),
        case("/etc/passwd.py::test_x"),
        case("../escape.py::test_x"),
        case("C:/abs.py::test_x"),
        case("tests/test_a.py::test_y"),
    ]
    assert executed_test_files(cases) == ["tests/test_a.py"]


def test_unparseable_sources_give_no_evidence() -> None:
    cases = [case("test_bad.py::test_x")]
    assert executed_test_bodies({"test_bad.py": "def broken(:"}, cases) == {}

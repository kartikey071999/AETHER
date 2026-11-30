"""LEDGER-authored example checks: executable assertions derived from acceptance criteria.

A criterion that states concrete string examples (``converts 'HTTPServerError' to
'http_server_error'``) is also checked by a small pytest module that LEDGER writes itself into
``<task workspace>/_ledger_checks/``. Everything here is pure and deterministic: examples come from
a fixed grammar, the callable under test is found by parsing (never importing) FORGE's test code,
and the module is rendered as text. LEDGER's own process never imports or executes FORGE code; the
module runs in a second sandboxed pytest process, isolated from FORGE's conftest files, ini
configuration and plugins (``ledger_pytest_argv``). See ``docs/ledger-authored-tests.md``.
"""

import ast
import keyword
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from aether.agents.ledger.workflow import CriterionResult, pytest_argv
from aether.communication.contracts import TestCaseResult
from aether.storage.models import ResultOutcome

# The security policy confines LEDGER's file_write to exactly this directory and file name shape
# (``aether.security.policy.LEDGER_CHECKS_*``).
CHECKS_DIR = "_ledger_checks"
MAX_EXAMPLES_PER_CRITERION = 8
MAX_CHECKS = 64

_QUOTE = r"(?:'[^'\n]{0,200}'|\"[^\"\n]{0,200}\"|`[^`\n]{0,200}`)"
_SELF_TRIGGERING = r"->|=>|\u2192|becomes|gives|yields|returns|produces|outputs"
_FORWARD = re.compile(
    rf"(?P<a>{_QUOTE})\s*(?P<link>{_SELF_TRIGGERING}|\bto\b|\binto\b|\bas\b)\s*(?P<b>{_QUOTE})",
    re.IGNORECASE,
)
_REVERSE = re.compile(
    rf"\b(?:returns?|gives?|yields?|produces?|outputs?)\s+(?P<b>{_QUOTE})\s+"
    rf"(?:for|from|given|on)\s+(?P<a>{_QUOTE})",
    re.IGNORECASE,
)
_TRIGGER = re.compile(
    r"\b(?:convert|map|transform|turn|normali[sz]e|format|render|rewrite|translate|encode|"
    r"decode|escape|slugif|change|return|produce)\w*",
    re.IGNORECASE,
)
_NEGATION = re.compile(
    r"\b(?:not|never|no|without|cannot|rejects?|raises?|fails?)\b|n't\b", re.IGNORECASE
)
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ENTRY_POINT = re.compile(
    r"^(?P<module>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)"
    r":(?P<attrs>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)$"
)
# Callables from these packages are test tooling or the standard library, never the capability.
_FOREIGN_ROOTS = frozenset(sys.stdlib_module_names) | {"pytest", "_pytest", "hypothesis"}
_FAILING = (ResultOutcome.FAILED, ResultOutcome.ERROR)


@dataclass(frozen=True, slots=True)
class Example:
    input: str
    expected: str


@dataclass(frozen=True, slots=True, order=True)
class Target:
    """A callable reached by importing ``module`` and following ``attributes``."""

    module: str
    attributes: tuple[str, ...]

    @property
    def label(self) -> str:
        return f"{self.module}:{'.'.join(self.attributes)}"


@dataclass(frozen=True, slots=True)
class ExampleCheck:
    criterion_index: int
    test_name: str
    target: Target
    example: Example


@dataclass(frozen=True, slots=True)
class CheckPlan:
    """The LEDGER-authored module for one verification run."""

    path: str
    checks: tuple[ExampleCheck, ...]
    # Indexes of example criteria LEDGER could not check (no unambiguous callable found).
    unresolved: tuple[int, ...]
    search_dirs: tuple[str, ...]

    def node_id(self, check: ExampleCheck) -> str:
        return f"{self.path}::{check.test_name}"


def _unquote(value: str) -> str:
    return value[1:-1]


def _valid_dotted(value: str) -> bool:
    return all(_IDENTIFIER.match(part) and not keyword.iskeyword(part) for part in value.split("."))


def criterion_examples(criterion: str) -> tuple[Example, ...]:
    """Input/expected string pairs a criterion states; ``()`` for criteria without examples."""
    found: list[tuple[int, Example]] = []
    spans: list[tuple[int, int]] = []
    needs_trigger: list[int] = []
    for match in _REVERSE.finditer(criterion):
        found.append((match.start(), Example(_unquote(match["a"]), _unquote(match["b"]))))
        spans.append(match.span())
    for match in _FORWARD.finditer(criterion):
        if any(start < match.end() and match.start() < end for start, end in spans):
            continue
        if match["link"].lower() in ("to", "into", "as"):
            needs_trigger.append(len(found))
        found.append((match.start(), Example(_unquote(match["a"]), _unquote(match["b"]))))
        spans.append(match.span())
    if not found:
        return ()
    remainder = criterion
    for start, end in sorted(spans, reverse=True):
        remainder = remainder[:start] + " " + remainder[end:]
    if _NEGATION.search(remainder):
        return ()
    if needs_trigger and not _TRIGGER.search(remainder):
        found = [item for index, item in enumerate(found) if index not in needs_trigger]
    ordered = [example for _, example in sorted(found, key=lambda item: item[0])]
    return tuple(dict.fromkeys(ordered))[:MAX_EXAMPLES_PER_CRITERION]


def has_examples(criteria: Iterable[str]) -> bool:
    return any(criterion_examples(criterion) for criterion in criteria)


def checks_filename(run_id: UUID) -> str:
    return f"test_ledger_{run_id.hex[:12]}.py"


def checks_path(run_id: UUID) -> str:
    """Where LEDGER writes the run's module, relative to the task workspace."""
    return f"{CHECKS_DIR}/{checks_filename(run_id)}"


def ledger_pytest_argv(python: str, run_id: UUID) -> list[str]:
    """The isolated pytest run for LEDGER's module; meant to run with ``_ledger_checks`` as cwd.

    - ``-P``: the working directory is not put on ``sys.path``, so no ``pytest.py`` planted
      there can replace pytest itself.
    - ``--config-file=<the module>``: a ``.py`` file carries no pytest configuration, so no
      ``pytest.ini``/``pyproject.toml``/``tox.ini``/``setup.cfg`` of FORGE's is discovered
      (and none of its ``addopts`` apply).
    - ``--noconftest``: no ``conftest.py`` anywhere is loaded.
    - ``--disable-plugin-autoload`` (pytest 8.4+): no installed plugin entry point is loaded.
    - ``--rootdir=.`` and ``-p no:cacheprovider`` come from ``pytest_argv``.
    """
    name = checks_filename(run_id)
    argv = pytest_argv(
        python, ["--noconftest", "--disable-plugin-autoload", f"--config-file={name}", name]
    )
    return [argv[0], "-P", *argv[1:]]


def ledger_cases(cases: Iterable[TestCaseResult]) -> list[TestCaseResult]:
    """The isolated run's cases, named as paths relative to the task workspace."""
    renamed = []
    for case in cases:
        name = case.name.replace("\\", "/")
        renamed.append(case.model_copy(update={"name": f"{CHECKS_DIR}/{name}"}))
    return renamed


def is_ledger_case(name: str) -> bool:
    return name.replace("\\", "/").startswith(f"{CHECKS_DIR}/")


def parse_entry_point(value: object) -> Target | None:
    """``"pkg.module:function"`` as a target; ``None`` when malformed."""
    if not isinstance(value, str):
        return None
    match = _ENTRY_POINT.match(value.strip())
    if match and _valid_dotted(match["module"]) and _valid_dotted(match["attrs"]):
        return Target(match["module"], tuple(match["attrs"].split(".")))
    return None


def declared_entry_point(*sources: Iterable[Mapping[str, object]]) -> str | None:
    """A FORGE-declared ``{"entry_point": "pkg.module:function"}``; malformed values are ignored."""
    for items in sources:
        for item in items:
            if isinstance(item, Mapping):
                target = parse_entry_point(item.get("entry_point"))
                if target is not None:
                    return target.label
    return None


@dataclass(frozen=True, slots=True)
class _Call:
    target: Target
    argument: str


def _dotted(node: ast.expr) -> list[str] | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return parts[::-1]


def _calls(source: str) -> list[_Call]:
    """Single-string-argument calls of imported callables, resolved through absolute imports."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    imported: dict[str, Target] = {}
    aliases: dict[str, str] = {}
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for alias in node.names:
                if alias.name != "*":
                    imported[alias.asname or alias.name] = Target(node.module, (alias.name,))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
                else:
                    modules.add(alias.name)
    calls: list[_Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or node.keywords or len(node.args) != 1:
            continue
        argument = node.args[0]
        if not isinstance(argument, ast.Constant) or not isinstance(argument.value, str):
            continue
        parts = _dotted(node.func)
        if not parts:
            continue
        target: Target | None = None
        if parts[0] in imported:
            base = imported[parts[0]]
            target = Target(base.module, (*base.attributes, *parts[1:]))
        elif parts[0] in aliases and len(parts) > 1:
            target = Target(aliases[parts[0]], tuple(parts[1:]))
        else:
            for size in range(len(parts) - 1, 0, -1):
                if ".".join(parts[:size]) in modules:
                    target = Target(".".join(parts[:size]), tuple(parts[size:]))
                    break
        if target is not None and target.module.split(".", 1)[0] not in _FOREIGN_ROOTS:
            calls.append(_Call(target, argument.value))
    return calls


def resolve_target(example: Example, calls: Sequence[_Call]) -> Target | None:
    """The callable FORGE's tests call with this input, else the only candidate they call."""
    direct = {call.target for call in calls if call.argument == example.input}
    if direct:
        return next(iter(direct)) if len(direct) == 1 else None
    candidates = {call.target for call in calls}
    return next(iter(candidates)) if len(candidates) == 1 else None


def plan_checks(
    run_id: UUID,
    criteria: Sequence[str],
    sources: Mapping[str, str],
    entry_point: str | None = None,
) -> CheckPlan:
    """Which examples LEDGER checks, against which callable, for one run."""
    declared = parse_entry_point(entry_point)
    calls = [call for name in sorted(sources) for call in _calls(sources[name])]
    checks: list[ExampleCheck] = []
    unresolved: list[int] = []
    for index, criterion in enumerate(criteria):
        examples = criterion_examples(criterion)
        if not examples:
            continue
        planned: list[ExampleCheck] = []
        for number, example in enumerate(examples, start=1):
            target = declared or resolve_target(example, calls)
            if target is None:
                planned = []
                break
            name = f"test_ledger_c{index + 1:02d}_e{number:02d}"
            planned.append(ExampleCheck(index, name, target, example))
        if not planned or len(checks) + len(planned) > MAX_CHECKS:
            unresolved.append(index)
            continue
        checks.extend(planned)
    directories = {name.replace("\\", "/").rpartition("/")[0] for name in sources}
    return CheckPlan(
        path=checks_path(run_id),
        checks=tuple(checks),
        unresolved=tuple(unresolved),
        search_dirs=tuple(sorted(directories)),
    )


_HEADER = '''"""Acceptance examples LEDGER derived from the criteria. Generated; do not edit."""

import importlib
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _relative in {dirs!r}:
    _entry = str(_ROOT / _relative) if _relative else str(_ROOT)
    if _entry not in sys.path:
        sys.path.insert(0, _entry)


def _call(module, attributes, value):
    target = importlib.import_module(module)
    for attribute in attributes:
        target = getattr(target, attribute)
    return target(value)
'''


def render_checks(plan: CheckPlan, criteria: Sequence[str]) -> str:
    """The pytest module text; every value is embedded with ``repr`` and never evaluated here."""
    # Root first in the loop so it ends up after the test directories on sys.path.
    dirs = ("", *(item for item in plan.search_dirs if item))
    parts = [_HEADER.format(dirs=dirs)]
    for check in plan.checks:
        target = check.target
        parts.append(
            f"\n\n# criterion: {criteria[check.criterion_index]!r}\n"
            f"def {check.test_name}():\n"
            f"    result = _call({target.module!r}, {target.attributes!r}, "
            f"{check.example.input!r})\n"
            f"    assert type(result) is str and result == {check.example.expected!r}\n"
        )
    return "".join(parts)


def apply_checks(
    results: Sequence[CriterionResult], plan: CheckPlan, cases: Sequence[TestCaseResult]
) -> list[CriterionResult]:
    """Fold LEDGER's checks into FORGE's criterion results.

    A criterion with examples passes only if its FORGE evidence passed and every LEDGER check for
    it passed; a failing check fails it; an example criterion LEDGER could not check is unproven.
    """
    outcomes = {case.name.replace("\\", "/"): case.outcome for case in cases}
    merged: list[CriterionResult] = []
    for index, result in enumerate(results):
        if index in plan.unresolved:
            merged.append(
                CriterionResult(
                    criterion=result.criterion,
                    passed=False,
                    tests=result.tests,
                    evidence=(
                        f"{result.evidence}; LEDGER found no unambiguous callable to check "
                        "this criterion's examples against"
                    )[:1000],
                    failed=result.failed,
                )
            )
            continue
        checks = [check for check in plan.checks if check.criterion_index == index]
        if not checks:
            merged.append(result)
            continue
        names = tuple(plan.node_id(check) for check in checks)
        states = [outcomes.get(name) for name in names]
        broken = [n for n, s in zip(names, states, strict=True) if s in _FAILING]
        passed = all(state is ResultOutcome.PASSED for state in states)
        if broken:
            detail = "failed: " + ", ".join(name.rsplit("::", 1)[-1] for name in broken[:5])
        elif passed:
            detail = f"{len(names)} passed against {checks[0].target.label}"
        else:
            detail = "did not run to a result"
        merged.append(
            CriterionResult(
                criterion=result.criterion,
                passed=result.passed and passed,
                tests=(*result.tests, *names),
                evidence=f"{result.evidence}; LEDGER example checks {detail}"[:1000],
                failed=result.failed or bool(broken),
            )
        )
    return merged

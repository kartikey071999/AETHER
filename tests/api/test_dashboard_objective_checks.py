from pathlib import Path

import pytest

from aether.api.dashboard import assets, render
from aether.storage.models import CapabilityStatus, ResultOutcome, TestVerdict
from aether.storage.repositories import (
    CapabilityRepository,
    ObjectiveRepository,
    RequirementRepository,
)
from aether.storage.repositories.test_runs import TestRunCounts, TestRunRepository

STATIC = Path(assets.__file__).parent / "static"
SCRIPT = "<script>alert('xss')</script>"
CHECKS = "_ledger_checks/test_ledger_0123456789ab.py"
PASSED, FAILED = ResultOutcome.PASSED, ResultOutcome.FAILED


async def seed(client, *, title, suite, results, verdict, counts):
    sessions = client.app.state.services.database.sessions
    objective = await ObjectiveRepository(sessions).create(title="Checks objective")
    requirement = await RequirementRepository(sessions).create(
        objective_id=objective,
        title=title,
        requirement_type="implementation",
        acceptance_criteria=["converts 'a' to 'b'"],
        created_by="SCOUT",
    )
    capabilities = CapabilityRepository(sessions)
    capability = await capabilities.register(
        name="Checked tool", actor="LEDGER", objective_id=objective, requirement_id=requirement
    )
    for status in (
        CapabilityStatus.PROPOSED,
        CapabilityStatus.APPROVED,
        CapabilityStatus.INSTALLED,
        CapabilityStatus.TESTED,
    ):
        await capabilities.transition(capability, status, actor="LEDGER")
    runs = TestRunRepository(sessions)
    run = await runs.create(suite=suite, capability_id=capability)
    for name, outcome in results:
        await runs.add_result(run, name=name, outcome=outcome)
    acceptance = [{"criterion": "converts 'a' to 'b'", "passed": verdict is TestVerdict.VERIFIED}]
    await runs.finish(
        run, verdict=verdict, acceptance_results=acceptance, counts=TestRunCounts(*counts)
    )
    return objective


def seed_sync(client, **options):
    return client.portal.call(lambda: seed(client, **options))


def page(client, objective):
    response = client.get(f"/dashboard/objectives/{objective}")
    assert response.status_code == 200
    return response.text


def test_ledger_checks_and_user_criteria_render(client):
    objective = seed_sync(
        client,
        title="User-specified: snake case",
        suite="tests/test_snake.py",
        results=[
            ("tests/test_snake.py::test_a", PASSED),
            ("tests/test_snake.py::test_b", PASSED),
            ("Aledger_checks/test_x.py::test_c", PASSED),
            (f"{CHECKS}::test_ledger_c00_e00", FAILED),
        ],
        verdict=TestVerdict.FAILED,
        counts=(3, 1, 0),
    )
    html = page(client, objective)
    assert html.count("from your criteria") == 1
    assert "User-specified: snake case" in html
    assert (
        "tests/test_snake.py: "
        '<span class="badge s-failed">failed</span> 3 passed, 1 failed, 0 errors'
    ) in html
    assert (
        '<span class="muted">FORGE&#x27;s tests:</span> '
        '<span class="badge s-passed">passed</span> 3 passed, 0 failed, 0 errors'
    ) in html
    assert (
        '<span class="muted">LEDGER&#x27;s own checks:</span> '
        '<span class="badge s-failed">failed</span> 0 passed, 1 failed, 0 errors'
    ) in html
    assert html.index("FORGE&#x27;s tests") < html.index("LEDGER&#x27;s own checks")


def test_data_view_splits_runs_by_role(client):
    objective = seed_sync(
        client,
        title="Plain requirement",
        suite="tests",
        results=[("tests/test_a.py::t", PASSED), (f"{CHECKS}::test_ledger_c00_e00", PASSED)],
        verdict=TestVerdict.VERIFIED,
        counts=(2, 0, 0),
    )
    detail = client.get(f"/dashboard/data/objectives/{objective}").json()
    [run] = detail["capabilities"][0]["verification_evidence"]
    assert run["checks"] == [
        {"role": "forge", "passed": 1, "failed": 0, "errors": 0, "verdict": "passed"},
        {"role": "ledger", "passed": 1, "failed": 0, "errors": 0, "verdict": "passed"},
    ]


def test_hostile_text_is_escaped(client):
    objective = seed_sync(
        client,
        title=f"User-specified: {SCRIPT}",
        suite=SCRIPT,
        results=[("tests/test_a.py::t", PASSED), (f"{CHECKS}::t", FAILED)],
        verdict=TestVerdict.FAILED,
        counts=(1, 1, 0),
    )
    html = page(client, objective)
    assert "<script>alert" not in html
    assert "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;" in html
    assert "from your criteria" in html


def test_pages_without_the_markers_are_unchanged(seeded):
    client, ids = seeded
    html = page(client, ids["objective"])
    assert "from your criteria" not in html
    assert "FORGE&#x27;s tests" not in html
    assert "LEDGER&#x27;s own checks" not in html
    assert (
        "Actual offline suite: "
        '<span class="badge s-verified">verified</span> 1 passed, 0 failed, 0 errors'
    ) in html
    assert "<td>Offline verification</td>" in html
    detail = client.get(f"/dashboard/data/objectives/{ids['objective']}").json()
    [run] = detail["capabilities"][0]["verification_evidence"]
    assert run["checks"] == []


@pytest.mark.parametrize(
    ("title", "marked"),
    [
        ("User-specified: x", True),
        ("User-specified:x", True),
        ("user-specified: x", False),
        ("A User-specified: x", False),
    ],
)
def test_only_a_leading_prefix_is_marked(title, marked):
    assert bool(render._criteria_badge(title)) is marked


def test_script_redraw_matches_the_server_markup():
    source = (STATIC / "dashboard.js").read_text(encoding="utf-8")
    assert f'const USER_CRITERIA_PREFIX = "{render.USER_CRITERIA_PREFIX}";' in source
    assert 'badge("from your criteria")' in source
    for role, label in render.CHECK_ROLES.items():
        assert f'{role}: "{label}"' in source

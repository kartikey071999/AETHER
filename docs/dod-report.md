# Definition of Done report

This report checks every item of README section 24 against evidence gathered on one host. It
states what was run, what passed, what failed, and what could not be verified. It does not claim
the complete autonomous system is finished: the items below describe the **foundation**, and
the incomplete features are listed at the end.

- **Branch:** `docs/dod-validation`, rebased onto `develop` at `ba656c3`. That includes the Build
  chat, #52 (FORGE and LEDGER resource estimates sized for a laptop), #53 (Setup page, provider keys
  entered in the front end) and #54 (the flaky grandchild-kill tests fixed).
- **Host:** Windows, Python 3.14.8 (`.python-version` is 3.14), uv-managed virtual environment,
  about 1.2 GB of free RAM during the demo run.
- **Evidence sources:** everything marked "run here" was run by the report's author on the rebased
  branch. The live PostgreSQL result (item 2) was **not** run by the author; it is evidence from
  the coordinator and is labelled as such.
- **Not run here:** PostgreSQL credentials were not available to the author, so the 7 PostgreSQL
  tests and the 6 live-provider tests were skipped in the suite run.

Status key: **Met** = verified by a run or test cited here. **Partly** = part is verified and
the gap is named (none at present). **Not met** = not shown to work.

> **Update, 2026-12-01.** This report's evidence is from the 2026-11-30 run and has not been
> re-run. Since then these changes merged to `develop`: Resume and Cancel in the Build chat (#56),
> resumed requests re-alert (#58), message contracts enforced by the engine (#60), CI on GitHub
> (#61, Ubuntu and Windows, Python 3.12–3.14), `aether models reconcile-reservations` (#62),
> LEDGER's own example checks in an isolated run (#64), the Build chat showing FORGE's code and
> LEDGER's verdict (#65) and the user-criteria fallback when research adopts nothing (#66). In this
> batch, T-089 makes ORCHESTR's final update name a user-specified requirement ("Built from your own
> criteria"); it is not merged yet.
> The gaps and incomplete features below reflect that. Test totals are still the 2026-11-30 figures.

## Summary

| # | Item | Status |
|---|------|--------|
| 1 | Starts successfully on Windows | Met |
| 2 | PostgreSQL initialization and migrations work | Met (SQLite run here; live PostgreSQL verified by the coordinator, not by the author) |
| 3 | All seven agent definitions load | Met |
| 4 | Distinct roles and validated contracts | Met |
| 5 | Objectives, tasks, requirements, messages, events persisted | Met |
| 6 | SCOUT and ROGUE collaborate through the shared workflow | Met |
| 7 | ORCHESTR schedules by dependencies and resources | Met |
| 8 | WARDEN enforcement cannot be bypassed by agent tool calls | Met |
| 9 | FORGE executes a harmless, approved task | Met (tests, and the live demo run here) |
| 10 | LEDGER records state changes and independently verifies the result | Met (tests, and the live demo run here) |
| 11 | MUSE prepares communication from an ORCHESTR request | Met |
| 12 | Interrupted work recovers safely | Met (PostgreSQL-only concurrency tests skipped here) |
| 13 | Automated tests cover the five areas | Met (suite green here; 13 skipped) |
| 14 | Documented startup and configuration example | Met |
| 15 | Accurate status reporting | Met by this report |

Two defects found by the first version of this report are resolved: the flaky process-tree tests
(fixed by #54) and the demo stalling on free RAM (fixed by #52). See [Resolved defects](#resolved-defects).

## Commands run and results

| Command | Result |
|---------|--------|
All run here on the rebased branch (2026-11-30):

| Command | Result |
|---------|--------|
| `uv run pytest -q` | **2219 passed, 13 skipped, 0 failed** in 427.25 s (2232 tests collected) |
| `uv run ruff check` | All checks passed |
| `uv run ruff format --check` | 365 files already formatted |
| `uv run aether check-config` | "Configuration is valid." |
| `uv run aether agents` | All seven agents listed with responsibilities |
| `uv run aether db upgrade` (temporary SQLite file) | "Database migrations applied.", exit 0 |
| `uv run aether run --once` (temporary SQLite file) | Exit 0; `runtime.security_initialized` (12 tools, policy fingerprint), `runtime.models_initialized`, `runtime.started` with all seven agents, `runtime.stopping`, `runtime.stopped` |
| `uv run aether security show` | Policy fingerprint and per-agent permissions printed |
| `uv run aether demo capability --timeout 240` (temporary SQLite file, scripted mock models) | **Exit 0.** Objective completed, LEDGER verdict `verified`, 3 passed / 0 failed, outbox file written (see items 9 and 10) |

Not run here: `aether db check` against PostgreSQL. It failed with `InvalidPasswordError` in the
earlier version of this report because the author had no credentials. The coordinator's live
PostgreSQL run is in item 2.

### The 13 skipped tests

- 6 live-provider tests in `tests/live/`, which run only when `AETHER_LIVE_TESTS` is set.
- 7 PostgreSQL tests (`test_scheduling_concurrent_engines.py` and
  `test_scheduling_dependency_race.py`), which need `AETHER_TEST_POSTGRES_URL`.

Neither group was run by the author.

## Resolved defects

The first version of this report (before the rebase) found two defects. Both are fixed on
`develop`:

| Defect | Before | Fixed by |
|--------|--------|----------|
| Four timing-sensitive tests in `tests/security/test_execution_hardening.py` (`test_grandchild_killed_after_normal_parent_exit`, `..._on_timeout`, `..._on_cancellation`, `test_containment_failure_invokes_psutil_cleanup_and_records_failure`) failed intermittently on Windows because Python start-up took longer than the tests allowed (for example `duration_seconds < 2` with 3.19 s and 3.77 s) | Suite: 4 failed, 2165 passed, 13 skipped | #54. The full suite now passes here: 2219 passed, 0 failed |
| `aether demo capability` timed out because the scheduler deferred FORGE ("Insufficient available RAM for the estimate": about 721 MB free against a 2048 MB estimate) | Demo: exit 1 | #52. Planned estimates are now laptop-sized (FORGE implementation 768 MB, LEDGER verification 512 MB). The demo now exits 0 with about 1.2 GB free |

I confirmed each by re-running on the rebased branch, not by reading the PR descriptions.
The README's stale opening paragraph and "Current implementation boundary" section were also
corrected in this change.

## Item by item

### 1. It starts successfully on Windows — Met

- `aether run --once` exited 0 against a migrated SQLite database. The recorded events included
  `runtime.security_initialized` (12 tools, policy fingerprint), `runtime.models_initialized`,
  `runtime.started` listing all seven agents, `scheduler.decision`, `runtime.stopping` and
  `runtime.stopped`.
- `aether check-config`, `aether agents` and `aether security show` run on Windows.
- The whole suite ran on Windows (2219 passed, 0 failed).
- Against PostgreSQL: see item 2 (coordinator evidence).

### 2. PostgreSQL initialization and migrations work — Met

- **Run here:** Alembic migrations `0001`–`0008` apply on SQLite (`aether db upgrade` and
  [`tests/unit/storage/test_storage_migrations.py`](../tests/unit/storage/test_storage_migrations.py)).
  The PostgreSQL bootstrap helpers (check and create) are tested with a mocked connection in
  [`tests/unit/test_db_bootstrap.py`](../tests/unit/test_db_bootstrap.py).
- **Coordinator evidence (not the author's run):** the coordinator verified PostgreSQL live on
  2026-11-30: PostgreSQL 18.6, migrations applied up to `0008`, and a chat objective
  (`f7cd921d`) ran end to end against it. LEDGER verified that objective: 4 tests passed, and each
  criterion was mapped to its test by reading the test code. The author did not repeat this run and
  cannot independently confirm it.
- **Still not run by the author:** the 7 PostgreSQL scheduling tests (concurrent engines and the
  dependency race) were skipped here because `AETHER_TEST_POSTGRES_URL` was not set.
- **To reproduce:** set `AETHER_DATABASE_URL` and `AETHER_TEST_POSTGRES_URL` to a database you
  control, then run `uv run aether db create`, `uv run aether db upgrade` and
  `uv run pytest tests/scheduling -q`.

### 3. All seven agent definitions load — Met

- `aether agents` lists ORCHESTR, SCOUT, ROGUE, FORGE, LEDGER, WARDEN and MUSE.
- `aether run --once` started all seven.
- [`tests/unit/agents/test_agent_factory.py`](../tests/unit/agents/test_agent_factory.py) and
  [`tests/unit/runtime/test_engine.py`](../tests/unit/runtime/test_engine.py) cover loading and
  startup. Definitions: [`agents/registry.py`](../src/aether/agents/registry.py).

### 4. Distinct roles and validated communication contracts — Met

- Each agent has its own package and responsibilities
  ([architecture.md](architecture.md#the-seven-agents)).
- [`communication/contracts.py`](../src/aether/communication/contracts.py) validates payloads and
  routes per message type and sender. Tests:
  [`tests/unit/communication/test_message_contracts.py`](../tests/unit/communication/test_message_contracts.py),
  `test_message_bus.py`, `test_message_claims.py`. WARDEN-only and MUSE-only restrictions are
  covered in the agent tests.

### 5. Objectives, tasks, requirements, messages and events are persisted — Met

- 30 or so relational tables ([`storage/models.py`](../src/aether/storage/models.py)) with
  repositories. 1115 unit tests, including `tests/unit/storage/`.
- The end-to-end tests read the result back from the database
  ([e2e.md](e2e.md)); the restart test shows no duplicates after a restart.
- Events are written to the database and, if that fails, to a JSONL spool replayed on start
  (`tests/recovery/test_recovery_spool.py`, `tests/unit/observability/`).

### 6. SCOUT and ROGUE can collaborate through the shared workflow — Met

- `tests/agents/scout/test_workflow.py` (including
  `test_concurrent_agents_persist_and_consolidate_adopted_requirement`),
  `tests/agents/rogue/test_alternatives.py` and the e2e happy path: concurrent research, ROGUE
  finding submitted to SCOUT, SCOUT adopts one approach and raises the requirement.
- In the live demo run here SCOUT and ROGUE both completed, SCOUT adopted `stdlib-str-methods`,
  and the requirement was approved with three criteria (AC1–AC3).

### 7. ORCHESTR schedules tasks using dependencies and resource constraints — Met

- `tests/agents/orchestr/test_orchestr_scheduling.py` (dependencies, low disk, concurrency, one
  build at a time), `tests/unit/runtime/test_engine.py`, `test_leases.py`, `test_worker_pool.py`,
  `tests/scheduling/test_scheduling_dependency_race.py`.
- Observed live in the demo run here: ORCHESTR recorded
  "task 'Security review…' is deferred for resources: Concurrent task limit reached" (the limit of
  two concurrent tasks) before releasing it, and the dependent tasks ran in order: security review,
  then implementation, then verification. Planned estimates are laptop-sized after #52
  (research 256 MB, implementation 768 MB, verification 512 MB).
- Before #52 the same demo on this host showed the RAM constraint being enforced the hard way:
  FORGE (2048 MB estimate) was deferred with "Insufficient available RAM for the estimate" at about
  721 MB free.
- **Gap:** the two concurrent-engine scheduling tests need PostgreSQL and were skipped here.

### 8. WARDEN's enforcement cannot be bypassed by agent-generated tool calls — Met

- Every tool call goes through `PermissionService.authorize`, then the adapter re-verifies. The
  design is in [architecture.md](architecture.md#security).
- Evidence: `tests/security/test_bypass_guard.py`, `test_permissions.py`,
  `test_security_policy.py`, `test_untrusted_content.py`, `test_subprocess_adapter.py`,
  `test_http_and_file_adapters.py`, `test_user_web_grants.py`,
  `tests/integration/test_security_wiring.py`, `tests/agents/warden/`. 241 tests in
  `tests/security/`.
- Caveat: "cannot be bypassed" is shown by these tests; it is not a proof. The policy is default
  deny and frozen at startup. The subprocess process-tree cleanup tests that were flaky are fixed
  (#54) and pass in the full run here.

### 9. FORGE can execute a harmless, approved implementation task — Met

- Tests: `tests/e2e/test_capability_workflow.py::happy_path` (FORGE builds `text_statistics`
  after a WARDEN decision for each subprocess), `tests/agents/forge/` (preflight, journal,
  rollback, failures), `tests/e2e/test_llm_runaway.py`.
- Live run here: `aether demo capability --timeout 240` (scripted mock models, temporary SQLite)
  **exited 0**. WARDEN decided FORGE's subprocess, and one FORGE execution run succeeded with
  exit 0. The scheduler released the implementation task after the approval wait.
- Before #52 this demo timed out because FORGE was deferred for RAM (see
  [Resolved defects](#resolved-defects)).

### 10. LEDGER records state changes and independently verifies the result — Met

- LEDGER records requirement events and its own verification runs
  (`tests/agents/ledger/`: success needs every criterion, a failed criterion blocks
  registration, "installed" is not "verified", a regression is recorded and the retest linked).
  It runs tests itself through the allow-listed `run_process` tool and reads test code with `ast`
  to match criteria (`test_ledger_code_evidence.py`).
- E2E: `buggy_module_fails_verification` shows a failing module is not marked verified.
- Live run here: LEDGER ran the acceptance tests itself (1 test run, `passed=3 failed=0 errors=0`),
  mapped AC1, AC2 and AC3 to `test_ac1_…`, `test_ac2_…` and `test_ac3_…`, recorded the verdict
  `verified`, registered the capability as verified, and ORCHESTR completed the objective
  ("all tasks completed and all criteria verified"). MUSE then delivered the outbox message.
- Coordinator evidence (not the author's run): on live PostgreSQL, LEDGER verified chat objective
  `f7cd921d` with 4 passed tests, each criterion mapped to its test by reading the test code.
- **Gap:** LEDGER writes its own checks only for criteria with quoted input/output examples
  (#64; see [ledger-authored-tests.md](ledger-authored-tests.md)). Other criteria are proven by
  FORGE's tests alone, so LEDGER still verifies largely the tests FORGE wrote. Those checks were
  added after this run and are not in its evidence.

### 11. MUSE can prepare user-facing communication from an ORCHESTR request — Met

- `tests/agents/muse/` (`test_delivery.py`, `test_rendering.py`, `test_dedupe.py`,
  `test_user_input.py`) and the e2e happy path (outbox file with **Verified** and **Uncertain**
  sections, interaction recorded, delivery confirmed).
- MUSE accepts only `communication.request` from ORCHESTR. The Build chat also shows MUSE's
  answer ([chat-demo.md](chat-demo.md)); `tests/api/test_chat.py`.

### 12. Interrupted work can be recovered safely — Met

- `tests/recovery/` (40 tests): worker crash, restart, cancellation, duplicate delivery,
  database failure, spool replay, approval expiry, provider retries. E2E
  `restart_mid_workflow`: no duplicate requirements, runs, test runs, capabilities or outbox
  files. Leases and claims: `tests/unit/runtime/test_leases.py`,
  `tests/unit/communication/test_message_claims.py`.
- **Gap:** multi-engine recovery on PostgreSQL was not run by the author (skipped tests, item 2).

### 13. Automated tests cover coordination, permissions, persistence, scheduling and recovery — Met

| Area | Tests |
|------|-------|
| Coordination | `tests/agents/` (510), `tests/e2e/` (12), `tests/unit/communication/` |
| Permissions | `tests/security/` (241), `tests/integration/test_security_wiring.py` |
| Persistence | `tests/unit/storage/`, `tests/unit/observability/` |
| Scheduling | `tests/scheduling/` (18, of which 7 need PostgreSQL), `tests/unit/runtime/`, orchestr scheduling tests |
| Recovery | `tests/recovery/` (40) |

Total: 2232 collected; **2219 passed, 0 failed, 13 skipped**. Every area has tests and the suite
is green on this host. The 13 skips (7 PostgreSQL, 6 live-provider) were not run. Lint is clean
(`ruff check` passed, 365 files formatted).

### 14. A documented startup procedure and configuration example are available — Met

- README "Local setup" and `.env.example`; [first-run.md](first-run.md) (first run and the Setup
  page for provider keys); [deployment.md](deployment.md) (PostgreSQL, multiple engines,
  retention); [dashboard.md](dashboard.md); [chat-demo.md](chat-demo.md); [e2e.md](e2e.md);
  [web-research.md](web-research.md). `aether check-config` validates a configuration without
  opening a database connection.
- The README states "Python 3.12 or newer" as declared and says 3.14 is what is tested.
- **Gap:** the author did not follow the whole procedure against PostgreSQL; the coordinator did
  (item 2).

### 15. Actual status, test results, incomplete features and known risks are reported accurately — Met by this report

- Real numbers are above; each "run here" number came from a command run on the rebased branch.
  Coordinator evidence is labelled as such.
- The README's opening paragraph and "Current implementation boundary" section were stale (they
  said the project "does not yet run autonomous agent workers"). They now describe the real state
  and point here.

## Incomplete features and known risks

**Not done or limited**

- PostgreSQL concurrency and multi-engine behaviour: the 7 PostgreSQL tests were skipped in the
  author's run. Live PostgreSQL init, migrations and one chat objective are coordinator evidence.
- The full autonomous system is **not** finished. What exists is the foundation, an end-to-end
  capability flow for one harmless capability, the Build chat and the Setup page.
- FORGE has a deterministic template only for `text_statistics`. Any other build needs a
  validated model plan; if the draft fails, the task blocks and escalates.
- LEDGER writes its own checks only for criteria with quoted examples (see item 10). Criteria
  without them are proven by FORGE's tests alone.
- If research adopts no approach, the objective can end blocked after the requirement wait,
  unless the request has completion criteria: then SCOUT raises a `User-specified` requirement
  from them. The Build chat has Resume and Cancel for a blocked or paused request (#56).
- Open: WARDEN's approval of LEDGER's second run has not been observed live.
- T-089 makes ORCHESTR's final update include "Built from your own criteria: <requirement title>"
  for a user-specified requirement, so MUSE's answer names it. That change is not yet in this
  branch's code; this report assumes it lands with T-089.
- Model quality, cost and limits depend on the configured providers; the 6 live-provider tests
  were not run. Provider keys saved on the Setup page are DPAPI-encrypted per value
  (current-user scope, app-specific entropy) with a user-only DACL on Windows; on other platforms
  they are stored unencrypted (marked `"encryption": "none"`) in a 0600 file. Legacy plaintext
  files are migrated on first load; undecryptable values are treated as not configured until
  re-entered.
- The Build page and API token are for a single local user on loopback.

**Risks**

- A rework task after a failed verification is still estimated at 2048 MB of RAM, so on a
  low-memory host that task can wait while the rest of the demo runs.
- At-least-once message delivery means handlers must stay idempotent; this is tested, not proven.
- Only Python 3.14 was run for this report. CI (#61) runs 3.12, 3.13 and 3.14 on Ubuntu and
  Windows, but that matrix is not part of this report's evidence.

## Reproduce

```powershell
uv sync --group dev
uv run pytest -q
uv run ruff check
uv run ruff format --check
uv run aether check-config
uv run aether db upgrade          # needs a reachable database
uv run aether demo capability     # laptop-sized estimates since #52
```

CI (`.github/workflows/ci.yml`, since #61) runs the lint, format and test steps on push and
pull request to `develop`.

# Definition of Done report

This report checks every item of README section 24 against evidence gathered on one host. It
states what was run, what passed, what failed, and what could not be verified. It does not claim
the complete autonomous system is finished: the items below describe the **foundation**, and
the incomplete features are listed at the end.

- **Branch:** `docs/dod-validation` (on top of the Build chat work)
- **Host:** Windows, Python 3.14.8 (`.python-version` is 3.14), uv-managed virtual environment
- **Not available on this host:** PostgreSQL credentials (see item 2) and more than about 0.7 GB of free RAM during the live demo

Status key: **Met** = verified by a run or test cited here. **Partly** = part is verified and
the gap is named. **Not met** = not shown to work.

## Summary

| # | Item | Status |
|---|------|--------|
| 1 | Starts successfully on Windows | Met |
| 2 | PostgreSQL initialization and migrations work | **Partly** (SQLite verified; live PostgreSQL not verified) |
| 3 | All seven agent definitions load | Met |
| 4 | Distinct roles and validated contracts | Met |
| 5 | Objectives, tasks, requirements, messages, events persisted | Met |
| 6 | SCOUT and ROGUE collaborate through the shared workflow | Met |
| 7 | ORCHESTR schedules by dependencies and resources | Met |
| 8 | WARDEN enforcement cannot be bypassed by agent tool calls | Met (4 flaky Windows tests in the same area, see item 13) |
| 9 | FORGE executes a harmless, approved task | Met in tests; **live demo did not finish on this host** |
| 10 | LEDGER records state changes and verifies independently | Met in tests; live demo did not reach LEDGER |
| 11 | MUSE prepares communication from an ORCHESTR request | Met |
| 12 | Interrupted work recovers safely | Met (PostgreSQL-only concurrency tests skipped) |
| 13 | Automated tests cover the five areas | **Partly** (4 failures, all timing-sensitive) |
| 14 | Documented startup and configuration example | Met |
| 15 | Accurate status reporting | Met by this report; the README's opening paragraph is stale |

## Commands run and results

| Command | Result |
|---------|--------|
| `uv run pytest -q` | **4 failed, 2165 passed, 13 skipped** in 377.27 s (2178 tests collected) |
| `uv run ruff check` | All checks passed |
| `uv run ruff format --check` | 358 files already formatted |
| `uv run aether check-config` | "Configuration is valid." |
| `uv run aether agents` | All seven agents listed with responsibilities |
| `uv run aether db check` (default PostgreSQL URL) | **Failed: `InvalidPasswordError`** (no credentials available) |
| `uv run aether db upgrade` (temporary SQLite file) | "Database migrations applied.", exit 0 |
| `uv run aether run --once` (temporary SQLite file) | Exit 0; events below |
| `uv run aether security show` | Policy fingerprint and per-agent permissions printed |
| `uv run aether demo capability --timeout 240` (temporary SQLite file) | **Timed out, exit 1** (see item 9) |

### The 13 skipped tests

- 6 live-provider tests in `tests/live/`, which run only when `AETHER_LIVE_TESTS` is set.
- 7 PostgreSQL tests (`test_scheduling_concurrent_engines.py` and
  `test_scheduling_dependency_race.py`), which need `AETHER_TEST_POSTGRES_URL`.

### The 4 failures

All in `tests/security/test_execution_hardening.py`:

- `test_grandchild_killed_after_normal_parent_exit`
- `test_grandchild_killed_on_timeout`
- `test_grandchild_killed_on_cancellation`
- `test_containment_failure_invokes_psutil_cleanup_and_records_failure`

They are not stable. The same file on its own gave 2 failed / 62 passed; three reruns of just
these tests gave 2, 3 and 1 failures, and later reruns 4, 3 and 3 failures. The failures seen were
`assert result.duration_seconds < 2` with actual values of 3.19 s and 3.77 s, and
`FileNotFoundError` on the `parent.pid` file the test polls for. Starting a Python subprocess takes
several seconds on this host, and the tests assume it is faster. I did not change the tests (out of
scope), and I did not establish whether they pass on a faster machine. The defect is reported to
the coordinator.

## Item by item

### 1. It starts successfully on Windows — Met

- `aether run --once` exited 0 against a migrated SQLite database. The recorded events included
  `runtime.security_initialized` (12 tools, policy fingerprint), `runtime.models_initialized`,
  `runtime.started` listing all seven agents, `scheduler.decision`, `runtime.stopping` and
  `runtime.stopped`.
- `aether check-config`, `aether agents` and `aether security show` run on Windows.
- The whole suite ran on Windows (2165 passed).
- **Gap:** I did not start it against PostgreSQL (item 2).

### 2. PostgreSQL initialization and migrations work — Partly

- **Verified:** Alembic migrations `0001`–`0008` apply on SQLite (`aether db upgrade` and
  [`tests/unit/storage/test_storage_migrations.py`](../tests/unit/storage/test_storage_migrations.py)).
  The PostgreSQL bootstrap helpers (check and create) are tested with a mocked connection in
  [`tests/unit/test_db_bootstrap.py`](../tests/unit/test_db_bootstrap.py).
- **Not verified:** a live PostgreSQL run. A PostgreSQL 18 service is running on this host, but
  `aether db check` with the default URL failed with `InvalidPasswordError`. I had no access to
  the configured credentials, so `db create` and `db upgrade` were not run against it, and the 7
  PostgreSQL tests were skipped.
- **To close the gap:** set `AETHER_DATABASE_URL` and `AETHER_TEST_POSTGRES_URL` to a database
  you control, then run `uv run aether db create`, `uv run aether db upgrade` and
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
  repositories. 1103 unit tests, including `tests/unit/storage/`.
- The end-to-end tests read the result back from the database
  ([e2e.md](e2e.md)); the restart test shows no duplicates after a restart.
- Events are written to the database and, if that fails, to a JSONL spool replayed on start
  (`tests/recovery/test_recovery_spool.py`, `tests/unit/observability/`).

### 6. SCOUT and ROGUE can collaborate through the shared workflow — Met

- `tests/agents/scout/test_workflow.py` (including
  `test_concurrent_agents_persist_and_consolidate_adopted_requirement`),
  `tests/agents/rogue/test_alternatives.py` and the e2e happy path: concurrent research, ROGUE
  finding submitted to SCOUT, SCOUT adopts one approach and raises the requirement.
- In the live demo on this host SCOUT and ROGUE both completed, SCOUT adopted
  `stdlib-str-methods`, and the requirement was approved with three criteria (AC1–AC3).

### 7. ORCHESTR schedules tasks using dependencies and resource constraints — Met

- `tests/agents/orchestr/test_orchestr_scheduling.py` (dependencies, low disk, concurrency, one
  build at a time), `tests/unit/runtime/test_engine.py`, `test_leases.py`, `test_worker_pool.py`,
  `tests/scheduling/test_scheduling_dependency_race.py`.
- Observed live: the scheduler **deferred FORGE** with "Insufficient available RAM for the
  estimate" (about 721 MB free against FORGE's 2048 MB estimate), and ORCHESTR recorded
  `pressure_pause` decisions. This shows the constraint is enforced.
- **Gap:** the two concurrent-engine scheduling tests need PostgreSQL and were skipped.

### 8. WARDEN's enforcement cannot be bypassed by agent-generated tool calls — Met

- Every tool call goes through `PermissionService.authorize`, then the adapter re-verifies. The
  design is in [architecture.md](architecture.md#security).
- Evidence: `tests/security/test_bypass_guard.py`, `test_permissions.py`,
  `test_security_policy.py`, `test_untrusted_content.py`, `test_subprocess_adapter.py`,
  `test_http_and_file_adapters.py`, `test_user_web_grants.py`,
  `tests/integration/test_security_wiring.py`, `tests/agents/warden/`. 241 tests in
  `tests/security/`.
- Caveat: the four failing tests (item 13) are about subprocess process-tree cleanup in this
  area. They are not bypass tests, but the cleanup guarantee is not demonstrated on this host.
- "Cannot be bypassed" is shown by these tests; it is not a proof. The policy is default deny and
  frozen at startup.

### 9. FORGE can execute a harmless, approved implementation task — Met in tests; live demo incomplete

- Tests: `tests/e2e/test_capability_workflow.py::happy_path` (FORGE builds `text_statistics`
  after a WARDEN decision for each subprocess), `tests/agents/forge/` (preflight, journal,
  rollback, failures), `tests/e2e/test_llm_runaway.py`.
- Live run: `aether demo capability --timeout 240` **timed out with exit 1**. FORGE stayed
  pending because the scheduler deferred it for RAM (item 7). The demo did not show FORGE
  executing on this host.
- The e2e tests pin the resources the demo cannot (they pass: 12 e2e tests, all in the 2165).

### 10. LEDGER records state changes and independently verifies the result — Met in tests; live demo did not reach it

- LEDGER records requirement events and its own verification runs
  (`tests/agents/ledger/`: success needs every criterion, a failed criterion blocks
  registration, "installed" is not "verified", a regression is recorded and the retest linked).
  It runs tests itself through the allow-listed `run_process` tool and reads test code with `ast`
  to match criteria (`test_ledger_code_evidence.py`).
- E2E: `buggy_module_fails_verification` shows a failing module is not marked verified.
- Live: not reached (item 9).
- **Gap:** LEDGER-authored tests are not implemented (follow-up T-072). LEDGER verifies the
  tests FORGE wrote.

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
- **Gap:** multi-engine recovery on PostgreSQL was not run (skipped tests, item 2).

### 13. Automated tests cover coordination, permissions, persistence, scheduling and recovery — Partly

| Area | Tests |
|------|-------|
| Coordination | `tests/agents/` (510), `tests/e2e/` (12), `tests/unit/communication/` |
| Permissions | `tests/security/` (241), `tests/integration/test_security_wiring.py` |
| Persistence | `tests/unit/storage/`, `tests/unit/observability/` |
| Scheduling | `tests/scheduling/` (18, of which 7 need PostgreSQL), `tests/unit/runtime/`, orchestr scheduling tests |
| Recovery | `tests/recovery/` (40) |

Total: 2178 collected; **2165 passed, 4 failed, 13 skipped**. All areas have tests, but the suite
is not green on this host: the four failures above are timing-sensitive tests in
`test_execution_hardening.py`. I have not shown they pass on a faster machine, so I do not claim
a clean suite. The skipped tests (PostgreSQL and live providers) were not run.
Lint is clean (`ruff check` passed, 358 files formatted).

### 14. A documented startup procedure and configuration example are available — Met

- README "Local setup" and `.env.example`; [deployment.md](deployment.md) (PostgreSQL, multiple
  engines, retention); [dashboard.md](dashboard.md); [chat-demo.md](chat-demo.md);
  [e2e.md](e2e.md); [web-research.md](web-research.md). `aether check-config` validates a
  configuration without opening a database connection.
- **Gap:** the README states "Python 3.12 or newer" while `.python-version` pins 3.14, and the
  procedure was not followed end to end against PostgreSQL.

### 15. Actual status, test results, incomplete features and known risks are reported accurately — Met by this report

- Real numbers are above; nothing here was inferred from another run.
- **Stale statement:** the README's opening paragraph and "Current implementation boundary"
  section still say the project "does not yet run autonomous agent workers" and that role-specific
  workflows are not implemented. Both are out of date (the seven agents run). I did not
  rewrite them in this task, only added the documentation index; see the report to the
  coordinator.

## Incomplete features and known risks

**Not done or limited**

- Live PostgreSQL initialization, migration and multi-engine behaviour were not verified here.
- The full autonomous system is **not** finished. What exists is the foundation, an end-to-end
  capability flow for one harmless capability, and the Build chat.
- FORGE has a deterministic template only for `text_statistics`. Any other build needs a
  validated model plan; if the draft fails, the task blocks and escalates.
- LEDGER-authored tests are not implemented (T-072).
- If research adopts no approach, the objective can end blocked after the requirement wait.
- Model quality, cost and limits depend on the configured providers; the 6 live-provider tests
  were not run.
- The Build page and API token are for a single local user.

**Risks**

- The four flaky hardening tests (item 13) make the suite unreliable on slow hosts.
- The scheduler needs about 2 GB free RAM for FORGE. On smaller hosts a demo stalls rather than
  fails fast.
- At-least-once message delivery means handlers must stay idempotent; this is tested, not proven.
- The 3.12 vs 3.14 Python difference means support for 3.12 is unverified.

## Reproduce

```powershell
uv sync --group dev
uv run pytest -q
uv run ruff check
uv run ruff format --check
uv run aether check-config
uv run aether db upgrade          # needs a reachable database
uv run aether demo capability     # needs about 2 GB free RAM
```

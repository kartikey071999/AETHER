# Architecture

This page describes how AETHER is put together as it exists in the repository today. It links to
the source for each part. For the product specification see the [README](../README.md); for the
status against the Definition of Done see [dod-report.md](dod-report.md).

## Overview

One process (`aether run` or `aether serve`) runs a single **runtime**. The runtime hosts seven
agents, a durable message bus, a deterministic scheduler, the security layer, model providers and
the observability pipeline. The database is the source of truth for everything: objectives,
tasks, messages, leases, decisions and events. Nothing important lives only in memory, so a
restart recovers from the records.

```
user ── chat / API ──► MUSE ──objective.create──► ORCHESTR ──task.assign──► SCOUT  ROGUE  FORGE  LEDGER  WARDEN
                                                    │  plans, schedules, escalates      │
                                                    └──────── durable message bus ◄─────┘
                         every tool call ──► PermissionService ──► adapter (re-verifies)
                         every state change ──► EventRecorder ──► DB (+ JSONL spool fallback)
```

| Layer | Package | Role |
|-------|---------|------|
| Runtime | [`runtime/`](../src/aether/runtime/) | Engine, worker pool, scheduler, leases, recovery |
| Agents | [`agents/`](../src/aether/agents/) | The seven agents and their registry |
| Communication | [`communication/`](../src/aether/communication/) | Message bus, message types, payload contracts |
| Security | [`security/`](../src/aether/security/), [`tools/`](../src/aether/tools/) | Policy, permissions, approvals, tool adapters |
| Skills and workflows | [`skills/`](../src/aether/skills/), [`workflows/`](../src/aether/workflows/) | Reusable building blocks and resumable DAGs |
| Models | [`models/`](../src/aether/models/) | Provider routing, budgets, circuit breakers (see the README's model-provider section). Interrupted budget reservations are released by `aether models reconcile-reservations` or, when enabled, at startup |
| Storage | [`storage/`](../src/aether/storage/), [`migrations/`](../migrations/) | SQLAlchemy records, repositories, Alembic |
| Observability | [`observability/`](../src/aether/observability/) | Typed events, logs, spool, retention |
| Interface | [`api/`](../src/aether/api/), [`chat/`](../src/aether/chat/), [`main.py`](../src/aether/main.py) | REST API, dashboard, chat intake, CLI |

## Runtime

[`runtime/bootstrap.py`](../src/aether/runtime/bootstrap.py) builds the `Runtime` with
`build_runtime`: database, event recorder and spool, security services, model services, scheduler
policy, resource monitor, the agents, a workflow engine and the engine itself. `start()`
configures logging, applies retention, replays the event spool and starts the engine.

### Engine

[`runtime/engine.py`](../src/aether/runtime/engine.py) owns the lifecycle:

1. **Recover** stale leases and in-flight messages left by an earlier process
   ([`recovery.py`](../src/aether/runtime/recovery.py)).
2. Take a first resource sample, start every agent and emit `runtime.security_initialized` and
   `runtime.models_initialized`.
3. Register the built-in workflows as verified.
4. Start the loops: one message loop and one tick hook per agent, the scheduler loop, the
   recovery loop, the claim-heartbeat loop and the resource loop. Then emit `runtime.started`.

Each agent gets its own context: a read-only permission view, an `AgentTools` facade bound to its
identity, its skills and workflows, and its work queue. Only WARDEN receives the approval service
and the security policy.

Before dispatch the engine checks each message against the receiving agent's accepted types and
the payload contract (`validate_message`). A message that breaks either is marked failed with a
structured `contract_violation` result (violation kind, route and the contract's own description;
no payload values), and the handler never runs.

`EngineLimits` defaults: 2 concurrent tasks, 1800 s task timeout, 60 s lease and message-claim
TTL, 1 s scheduler interval, 15 s recovery interval, 30 s agent tick.

### Scheduler

[`runtime/scheduler.py`](../src/aether/runtime/scheduler.py) is deterministic and has no model
calls. Each tick the engine turns ready tasks into candidates (estimated RAM, disk, priority,
waiting time) and calls `choose_next`. A task is ineligible when:

- it is not ready or a dependency is unsatisfied;
- the concurrent task limit (default 2) or the concurrent build limit (default 1) is reached;
- host CPU is above the 85 % ceiling or below the task's estimate;
- available RAM is below the task's estimate;
- running it would breach the free-disk reserve (default 5 GB).

The default planned estimates are sized for a laptop (research 256 MB, consolidation 128 MB,
security review 64 MB, FORGE implementation 768 MB, LEDGER verification 512 MB;
[`orchestr/planner.py`](../src/aether/agents/orchestr/planner.py)).

Among eligible tasks the score is the base priority plus capped wait-time aging (one point per
hour, at most 30) plus deadline urgency. Every decision, including each deferral reason, is
recorded as a `scheduler.decision` event.

### Workers, leases and control

- [`worker.py`](../src/aether/runtime/worker.py): `WorkerPool` runs tasks under concurrency
  limits and timeouts and renews leases while a task runs.
- [`leases.py`](../src/aether/runtime/leases.py): `LeaseManager` acquires, renews, releases and
  recovers expired leases with compare-and-set updates, so two engines cannot own one task.
- [`control.py`](../src/aether/runtime/control.py): durable, cooperative pause and cancel.
- [`resource_monitor.py`](../src/aether/runtime/resource_monitor.py): psutil samples of CPU, RAM
  and free disk, persisted as resource measurements.
- [`shutdown.py`](../src/aether/runtime/shutdown.py) and
  [`lifecycle.py`](../src/aether/runtime/lifecycle.py): orderly stop and agent lifecycle.

Running several engines against one database is supported on PostgreSQL only; see
[deployment.md](deployment.md).

## The seven agents

Roles are fixed by the specification and registered in
[`agents/registry.py`](../src/aether/agents/registry.py). Each package exposes an `AGENT_CLASS`
that [`agents/factory.py`](../src/aether/agents/factory.py) loads; the shared base is
[`agents/base.py`](../src/aether/agents/base.py).

| Agent | Package | What it does |
|-------|---------|--------------|
| **ORCHESTR** | [`agents/orchestr/`](../src/aether/agents/orchestr/) | Accepts objectives, plans a dependency graph from deterministic templates (capability, research or implementation; an LLM may only refine it), releases tasks, tracks blockers, escalates, completes objectives and asks MUSE to tell the user. It also pauses and resumes work under resource pressure, and grants a user's reference URLs for read-only fetching. A resumed objective starts a new requirement-wait episode. |
| **SCOUT** | [`agents/scout/`](../src/aether/agents/scout/) | Conventional research, consolidation of findings, the roadmap and requirements. It alone decides which approach is adopted (one per objective). If none is adopted for a user request that has completion criteria, it raises a `User-specified` requirement from those criteria. |
| **ROGUE** | [`agents/rogue/`](../src/aether/agents/rogue/) | Unconventional alternatives and critique, with a curated fallback when no model is available. It submits findings to SCOUT and never adopts anything itself. |
| **FORGE** | [`agents/forge/`](../src/aether/agents/forge/) | Builds in a per-task workspace from a deterministic template or a validated LLM plan, with preflight checks, a journal and rollback. It never certifies its own work and sends `verification.request` to LEDGER. |
| **LEDGER** | [`agents/ledger/`](../src/aether/agents/ledger/) | Keeps the requirements ledger and verifies independently. It runs FORGE's tests itself through the allow-listed `run_process` tool, parses the result and maps each criterion to an executed test. For criteria with quoted examples it also writes and runs its own checks in a second isolated run (see [ledger-authored-tests.md](ledger-authored-tests.md)). Deterministic; no model calls. |
| **WARDEN** | [`agents/warden/`](../src/aether/agents/warden/) | Reviews operations against deterministic rules and records decisions bound to the operation's input hash. An optional LLM risk summary is advisory only. |
| **MUSE** | [`agents/muse/`](../src/aether/agents/muse/) | Prepares user-facing communication from an ORCHESTR request. It renders deterministically, keeps preferences, suppresses duplicate notices and writes outbox files. It accepts only `communication.request` from ORCHESTR. |

### The capability plan

For a capability objective ORCHESTR plans: SCOUT and ROGUE research → consolidation → WARDEN
security review → FORGE implementation → LEDGER verification. The FORGE task is held until an
approved requirement exists, and ORCHESTR escalates once if none appears within
`requirement_wait_minutes`. The full step-by-step flow and its limitations are in
[e2e.md](e2e.md).

### How LEDGER decides a criterion

For each completion criterion LEDGER tries, in order: an explicit test mapping, a match on the
test name, and a match on the test's code. The code match parses the test source with `ast`
(never importing it): a test supports a criterion if it uses every quoted literal from the
criterion, or its docstring states the criterion. A criterion that gives quoted input/output
examples also gets LEDGER's own checks, generated from the criterion and run in a separate pytest
process; the criterion passes only if FORGE's evidence and those checks both pass. A capability is
verified only when every criterion has a passing test. Verdicts are `verified`, `failed` or
`inconclusive`. The rules are in [ledger-authored-tests.md](ledger-authored-tests.md).

## Communication

- [`communication/messages.py`](../src/aether/communication/messages.py): `AgentId`,
  `MessageType` (about 30 types), `MessageStatus` and `AgentMessage`.
- [`communication/contracts.py`](../src/aether/communication/contracts.py): a frozen Pydantic
  payload model per message type, plus the `ROUTES` and `SENDERS` tables. `validate_message` and
  `check_route` reject a message with the wrong payload, sender or target, so each agent can only
  send what its role allows. The engine applies these checks before dispatch (see
  [Runtime](#runtime)).
- [`communication/bus.py`](../src/aether/communication/bus.py): `MessageBus` stores messages in
  the database. `publish` is idempotent; `claim` takes a message with an expiry;
  `mark_processing` / `mark_processed` / `mark_failed` settle it; `renew_claims`,
  `requeue_in_flight` and `release_claims` support recovery. Delivery is at-least-once, so
  handlers are idempotent.

## Security

Default deny. Agents never touch the filesystem, network or subprocesses directly; they go
through tools, and every tool call is authorized.

- [`security/policy.py`](../src/aether/security/policy.py): the immutable `SecurityPolicy`
  (allow-lists for executables and hosts, filesystem roots, output and response size limits,
  which operation kinds need approval or a user authorization), frozen at startup.
- [`security/operations.py`](../src/aether/security/operations.py): `Operation` and
  `OperationKind` (subprocess, http_request, web_fetch, package_install, repo_clone, file_write,
  file_read, llm_call, config_change, credential_access, network_scan). `input_hash` is a SHA-256
  over the canonical JSON of the security-relevant fields.
- [`security/permissions.py`](../src/aether/security/permissions.py): `PermissionService.authorize`
  checks the agent's declared permission, runs static policy checks, looks up WARDEN's latest
  decision for that `input_hash` and, for high-risk kinds, requires an explicit user approval.
  It returns a single-use in-memory `Authorization`. Every allow and block is a durable event.
- [`security/approvals.py`](../src/aether/security/approvals.py): the approval service, available
  to WARDEN only. Silence and expiry never authorize.
- [`security/untrusted.py`](../src/aether/security/untrusted.py): fetched web text is wrapped as
  untrusted content and cannot become instructions.
- [`tools/registry.py`](../src/aether/tools/registry.py) and
  [`tools/facade.py`](../src/aether/tools/facade.py): `ToolRegistry.invoke` builds the operation
  and authorizes it, and the adapter re-verifies before acting. The adapters in
  [`tools/adapters/`](../src/aether/tools/adapters/) cover files, HTTP, the outbox and
  subprocesses (with process-tree containment). Web research tools are in
  [`tools/web/`](../src/aether/tools/web/); see [web-research.md](web-research.md).

Twelve tools are registered: `deliver_outbox_message`, `docs.search`, `github.repo`,
`github.search`, `http_request`, `pypi.package`, `read_file`, `run_process`, `web.extract`,
`web.fetch`, `web.links` and `write_file`. Inspect the live policy with `aether security show`.

When a user pastes a URL in chat, ORCHESTR records a read-only `web_fetch` grant for that host,
for that objective, for 24 hours. See [chat-demo.md](chat-demo.md).

LEDGER has one narrow extra write grant, `verification.author`, which allows `file_write` only
for a generated `test_ledger_<hex>.py` directly under `_ledger_checks` in a task workspace. The
policy enforces that path and file-name rule, and no other agent can write there. Details are in
[ledger-authored-tests.md](ledger-authored-tests.md).

## Skills and workflows

- [`skills/`](../src/aether/skills/): typed building blocks. Each agent sees only its own
  through an `AgentSkills` facade. Built-ins are `WebGather`, `ScreenUntrusted`, `Summarise` and
  `Structured`.
- [`workflows/`](../src/aether/workflows/): declarative, acyclic skill DAGs with `${input...}`
  and `${steps...}` references. `WorkflowEngine` persists runs and steps so a run resumes after a
  restart. Agents may propose workflows only in their own namespace; a definition moves
  proposed → approved → verified (or rejected / disabled). Built-ins are registered as verified
  when the engine starts.

## Storage and migrations

[`storage/models.py`](../src/aether/storage/models.py) defines about 30 `*Record` tables
(objectives, tasks, requirements, messages, events, security decisions, resource measurements,
execution and test runs, authorization requests, interactions, provider usage, workflow
definitions/runs/steps, user web grants and chat messages, among others). Repositories live in
[`storage/repositories/`](../src/aether/storage/repositories/). Task transitions write their
audit event in the same transaction.

The default database is PostgreSQL (`postgresql+asyncpg://…@localhost:5432/aether`);
SQLite is used in tests. [`storage/bootstrap.py`](../src/aether/storage/bootstrap.py) checks and
creates the PostgreSQL database. Alembic revisions `0001`–`0008` are in
[`migrations/versions/`](../migrations/versions/). CLI: `aether db upgrade`, `check`
and `create`.

## Observability

- [`observability/events.py`](../src/aether/observability/events.py): typed, validated event
  payloads grouped by `EventCategory` (runtime, agent, security, test, resource, error, decision,
  objective, task, message, capability, requirement, research, authorization, provider, workflow
  and more).
- [`recorder.py`](../src/aether/observability/recorder.py): writes events to the database.
  [`spool.py`](../src/aether/observability/spool.py): if the database write fails, events go to a
  fsynced JSONL spool that is replayed on the next start.
- [`logging.py`](../src/aether/observability/logging.py): redacted JSON-lines files per category
  with rotation. [`redaction.py`](../src/aether/observability/redaction.py) removes secrets;
  [`retention.py`](../src/aether/observability/retention.py) applies retention.
- `aether events tail` follows the log.

## API and dashboard

[`api/app.py`](../src/aether/api/app.py) builds the FastAPI app and
[`api/routers.py`](../src/aether/api/routers.py) holds the read endpoints (`/health`, `/agents`,
`/objectives`, `/tasks`, `/requirements`, `/capabilities`, `/security/*`, `/scheduler/decisions`,
`/resources`, `/errors`, `/executions`, `/tests`, `/events`, `/messages`, `/providers/usage`).
Writes need `AETHER_API_TOKEN` as a Bearer token: `POST /objectives`,
`POST /authorizations/{id}/respond`, `POST /tasks/{id}/pause|cancel|resume`, `POST /chat/messages`
and `POST /chat/objectives/{id}/cancel|resume` ([`api/chat.py`](../src/aether/api/chat.py)).

The dashboard in [`api/dashboard/`](../src/aether/api/dashboard/) is server-rendered with a CSP
that forbids inline scripts. Pages: overview, objectives, tasks, security, resources, providers,
events, the Build chat and Setup. The Setup page (`/dashboard/setup`, backed by the admin-only
[`api/setup.py`](../src/aether/api/setup.py) routes under `/setup`) lets the operator enter
model-provider credentials in the browser. They are saved to `credentials.json` in the data
directory by [`settings_store`](../src/aether/settings_store/__init__.py): on Windows each value is
DPAPI-encrypted (current-user scope, app-specific entropy) and the file has a user-only DACL; on
other platforms values are unencrypted, marked `"encryption": "none"`, in a 0600 file. Legacy
plaintext files are migrated on first load, and undecryptable values are treated as not
configured until re-entered. Saved values override `.env`, and `aether serve` swaps its model
clients without a restart; see
[first-run.md](first-run.md). See [dashboard.md](dashboard.md) and [chat-demo.md](chat-demo.md).

`aether serve` runs the agents and the dashboard in one process; `aether api serve` runs the API
alone.

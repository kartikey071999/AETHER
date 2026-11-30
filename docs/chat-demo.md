# Build chat demo

The Build page lets you ask AETHER for a capability in plain language and watch the agents
build it. A message becomes a real user objective. ORCHESTR plans it, SCOUT and ROGUE research,
WARDEN reviews, FORGE builds, LEDGER verifies, and MUSE writes the answer. Everything shown on the
page is read back from the database records.

This is a working slice of the system, not a finished autonomous product. See
[Known limitations](#known-limitations).

## Run it

From PowerShell in the repository root, with the database configured and migrated
(see [deployment.md](deployment.md)):

```powershell
uv run aether db upgrade
uv run aether serve
```

`aether serve` starts the agents and the dashboard in one process. It binds to `AETHER_API_HOST`
(default `127.0.0.1`) and `AETHER_API_PORT` (default `8000`). Ctrl+C stops everything. No model
credentials are needed to start it; see [first-run.md](first-run.md).

The token that authorizes sending:

- If `AETHER_API_TOKEN` is set, the page asks for it the first time. It is kept in the browser's
  `sessionStorage` and sent only as an `Authorization: Bearer` header.
- If it is not set, `aether serve` generates a one-time token for this run and prints a link
  such as `http://127.0.0.1:8000/dashboard/chat#token=...` once the listener is ready. The token
  is in the URL fragment, so the browser never sends it to the server. Open that link. The link
  opens **Setup** instead of the Build page when no LLM provider is configured.

### Setup page

`/dashboard/setup` lets you enter model-provider credentials in the browser instead of editing
`.env` (details and storage caveats in [first-run.md](first-run.md)):

1. Enter the admin token and select **Connect**.
2. For Azure OpenAI, Azure AI Foundry (Anthropic) or Groq, fill in the fields. GitHub's token is
   optional and is for web research, not an LLM provider.
3. **Test** sends a small live request (it may incur provider charges, times out after 15 s and
   shows only success or an error code), then **Save**.
4. **Continue to Build**.

Saved values override `.env`, take effect immediately in `aether serve` without a restart, and are
never shown again. They are stored in `AETHER_DATA_DIR/credentials.json`: on Windows each value
is DPAPI-encrypted (current-user scope, app-specific entropy) and the file has a user-only ACL; on
other platforms values are unencrypted (marked `"encryption": "none"`) in a 0600 file, so protect
that directory. Older plaintext files are migrated on first load, and values that cannot be
decrypted (another user or machine) count as not configured until re-entered. See
[first-run.md](first-run.md). The API behind the page is `GET /setup/providers`,
`PUT /setup/providers/{provider}` and `POST /setup/providers/{provider}/test`, all admin-token
only.

### Using the Build page

Open `/dashboard/chat`, type a request and press **Ctrl+Enter** (or Send). The page refreshes
every 3 seconds while work is in progress, and more slowly when idle.

Real models are used for research and planning when providers are configured (Setup page or the
README's model-provider section). Without configured models, research falls back to curated and
local logic and the result will be thin.

## What to type

Plain prose is enough:

```text
Build a function that counts words, lines and characters in a text.
```

Bullet or numbered lines become the **completion criteria** LEDGER will check:

```text
Build a text statistics helper, following https://docs.python.org/3/library/stdtypes.html

- counts "a b c" as three words
- returns zeros for the empty string
- counts non-ASCII characters by code point
```

URLs in the message are reference pages the agents may read (below).

## What happens to a message

1. **Parse** ([`chat/intake.py`](../src/aether/chat/intake.py)). Empty text and text over 8000
   characters are refused. URLs (at most 10, trailing punctuation stripped) become reference
   URLs. Bullet and numbered lines (at most 12, 500 characters each) become completion criteria.
   The title is the first sentence (at most 120 characters), else the first criterion, else
   "Build what the documentation at <hosts> describes".
2. **Queue** ([`chat/service.py`](../src/aether/chat/service.py)). MUSE sends an
   `objective.create` message to ORCHESTR with priority 70, and the API returns `202` with the
   thread id and status `queued`.
3. **Grant** (ORCHESTR intake). Only a message from MUSE (the user) may carry reference URLs.
   For each public DNS host, ORCHESTR records a read-only `web_fetch` grant for that objective
   (security event `security.user_grant_recorded`), valid 24 hours, at most 10 hosts. IP
   addresses, `localhost` and single-label hosts are never granted. Grants are made before
   planning, so the first research task can already read the pages.
4. **Plan.** ORCHESTR classifies the objective and creates the dependent tasks:
   SCOUT and ROGUE research, consolidation, WARDEN security review, FORGE implementation, LEDGER
   verification. Research is scoped to your reference pages.
5. **Research and adoption.** ROGUE submits its findings to SCOUT, which adopts one approach and
   raises a requirement carrying your criteria. If research adopts nothing but your message has
   completion criteria, SCOUT raises a requirement titled `User-specified: <title>` built from
   those criteria instead. It is marked low confidence and still goes through WARDEN, FORGE and
   LEDGER. Without criteria, nothing is raised (see [Known limitations](#known-limitations)).
6. **Review.** WARDEN decides each subprocess FORGE and LEDGER will run, bound to the
   operation's hash. Nothing runs without a matching decision.
7. **Build.** FORGE writes the code and tests in a per-task workspace from a deterministic
   template or a validated model plan. Its model is not offered network tools: research is
   SCOUT's job.
8. **Verify.** LEDGER runs FORGE's tests itself and maps each criterion to a passing test, matching
   by name or by reading the test source with `ast` (it never imports it). For a criterion that
   gives quoted input/output examples (`'IN' -> 'OUT'`), LEDGER also writes and runs its own
   checks in a second, isolated pytest run, which needs its own WARDEN approval. Only a criterion
   with a passing test (and, where it has examples, a passing LEDGER check) counts as verified.
   See [ledger-authored-tests.md](ledger-authored-tests.md).
9. **Answer.** ORCHESTR asks MUSE to tell you. The page shows MUSE's latest message, with
   separate **Verified** and **Uncertain** sections, and also writes it to
   `data_dir/outbox/*.md`.

## Status questions

A short message that asks about progress ("status?", "any update?", "how is it going?") is not a
new request. It is answered **instantly**: the `POST /chat/messages` response already carries the
answer with status `answered` (no queueing, no ORCHESTR round trip), and the page shows it as
AETHER's reply. The answer is built from that thread's own earlier objectives (up to the last
five): each line gives the title, the objective status and a task progress summary. No objective is
created. With no earlier request in the thread it says nothing is being built yet. A message that
contains URLs, bullet lists or a build verb is always treated as a request.

## The page

Each request turn shows the objective title and status, a pipeline of its tasks, a timeline of
the latest events (up to 80, for objective, task, research, requirement, security, workflow,
skill, capability, test, execution, verification and implementation) and the final answer.
Threads are listed on the left; `?thread=<id>` links to one. The page is server-rendered, escapes
all user and model text, and has no inline scripts.

Two more parts appear on a request turn:

- **Code FORGE wrote.** A collapsed "Code FORGE wrote" section lists the files FORGE reported
  for its latest successful attempt, with LEDGER's verdict line (for example
  `LEDGER: verified (3 passed, 0 failed)`) visible without opening it. Only files inside that
  task's workspace are read: at most 10 files, 64 KiB each, and no links, binary files or
  paths outside the workspace. Anything skipped is shown with the reason.
- **Resume and Cancel.** A request that is blocked or paused shows **Resume** and **Cancel**.
  Cancel also works while the request is active. Both ask ORCHESTR to change the objective's
  status, like any other status change. After a resume you are alerted again only if the last
  alert was more than an hour ago. Resume starts a fresh wait for an approved requirement
  (10 minutes by default); it does not add a source, so send the request again with a
  documentation link when research found none.

The same data is available from the API, with the Bearer token for posting:

| Endpoint | Purpose |
|----------|---------|
| `POST /chat/messages` | Send a message (`202`) |
| `POST /chat/objectives/{id}/cancel` | Cancel a chat request (`202`, admin token). Allowed from active, blocked or paused |
| `POST /chat/objectives/{id}/resume` | Resume a chat request (`202`, admin token). Allowed from blocked or paused; optional `{"reason": "..."}` (at most 500 characters) |
| `GET /chat/threads` | List threads |
| `GET /chat/threads/{id}` | One thread with objectives, tasks, timeline, code and answer |

## Tests

These run offline against SQLite and mock models:

```powershell
uv run pytest tests/api/test_chat.py tests/api/test_chat_code.py tests/unit/chat -q
```

They cover token enforcement, a message becoming a queued objective, the thread view, 404
handling, escaped rendering, token generation in `aether serve`, the status-question rules,
Resume and Cancel (including the statuses each one allows), and the code and verdict display.
The full capability flow with mock models is in [e2e.md](e2e.md).

## Known limitations

- **No usable source, no build, unless you gave criteria.** If research adopts nothing, a
  request with completion criteria gets a `User-specified` requirement (see step 5), and the
  build can proceed. A request without criteria, or one that ORCHESTR generated, gets none:
  FORGE stays held and ORCHESTR escalates after `requirement_wait_minutes` (default 10). The
  objective can then end blocked; use Resume after sending a documentation link, or Cancel.
- **FORGE has no generic deterministic plan.** Only the known capability template
  (`text_statistics`) builds without a model. Anything else needs a validated model plan, and if
  the single draft fails the task blocks and is escalated.
- **Host resources.** The scheduler still defers a task whose estimate does not fit the free RAM,
  CPU or disk ("Insufficient available RAM for the estimate"). Since #52 the planned estimates are
  sized for a laptop (FORGE implementation 768 MB, LEDGER verification 512 MB, research 256 MB)
  instead of 2048 MB, so the demo no longer stalls on ordinary machines. A rework task after a
  failed verification is still estimated at 2048 MB, so on a very low-memory host that one can
  wait.
- **LEDGER writes only its own example checks.** It writes and runs checks only for criteria
  with quoted examples. Other criteria (behaviour, performance, errors, "is idempotent") are
  still proven only by FORGE's tests. See [ledger-authored-tests.md](ledger-authored-tests.md)
  for what those checks do and do not cover.
- **Open: WARDEN's approval of LEDGER's second run has not been seen live.** The second run
  needs its own WARDEN decision. Tests cover that path, but no live chat run has shown it yet.
- **Open: MUSE's answer does not yet name a user-specified requirement.** When the requirement
  comes from your criteria (see step 5), the answer does not say so.
- **Read-only access to references.** The grant allows fetching pages from the listed hosts
  only. Nothing else is opened up, and high-impact actions still need an explicit approval.
- **Single user, local only.** The page is meant for `127.0.0.1` with one shared token. It has no
  accounts and is not hardened for exposure on a network.
- **Scripted models are for tests and `aether demo` only.** In `aether serve`, quality depends on
  the configured providers and their budgets.

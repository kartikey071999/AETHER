# AETHER in one page

**AETHER is a team of seven AI helpers that runs on your own computer.** You tell it, in plain
words, what you want built, optionally with a link to documentation it should learn from. The team
then researches how to do it, checks that it is safe, writes the code, tests that code
independently, and tells you what happened. Every step is recorded, nothing risky runs without a
security check, and if the computer restarts, the work picks up where it stopped.

## What it can do, from the biggest features to the smallest

### 1. Build things from a chat message
Open the **Build** page, describe what you need ("Build a slugify helper that turns titles into URL
slugs"), and add `- ` lines for the things it must get right. AETHER turns your message into a piece
of work, shows each helper's progress live, and ends with an answer that says what was built and
what was verified. You can paste a documentation link and AETHER will read that site for you.

### 2. A team where everyone has one job
| Helper | Its job, in short |
|---|---|
| **ORCHESTR** | The planner. Breaks your request into steps and decides what runs when. |
| **SCOUT** | The researcher. Looks for the normal, proven way to do it. |
| **ROGUE** | The challenger. Looks for unusual alternatives and weak spots. |
| **WARDEN** | The security guard. Must approve anything risky before it runs. |
| **FORGE** | The builder. Writes the code and its tests in a private work folder. |
| **LEDGER** | The inspector. Runs the tests itself and never trusts a "done" claim. |
| **MUSE** | The messenger. Writes the reports and answers you read. |

### 3. Safety comes first
Everything is forbidden unless it is explicitly allowed. Each helper may only use the tools it
needs, and WARDEN reviews risky actions (running programs, network calls) one by one. A link you
paste is trusted for that one request only, read-only, and only for a limited time. Secrets such as
API keys are never shown back to you or written to logs, and the web pages only answer requests
addressed to your own computer.

### 4. Independent checking, not self-grading
The builder never marks its own work as finished. LEDGER runs the tests itself and checks every one
of your `- ` requirements against a test that really exercises it. If a requirement gives an example
(`converts 'Hello World' to 'hello_world'`), LEDGER also writes and runs its own check for it,
in a separate test run that the builder cannot influence.

### 5. Nothing is lost
Requests, steps, decisions, messages and test results are saved in a PostgreSQL database. If AETHER
crashes or the computer restarts, unfinished work is recovered safely and continues without being
done twice.

### 6. A clear view of what is happening
The **dashboard** (dark mode included) shows the overview, every request and its steps, security
decisions, CPU/RAM/disk use, AI provider status and the full event history. It updates live.

### 7. Easy setup
The **Setup** page lets you enter and test your AI provider keys (Azure OpenAI, Azure Anthropic,
Groq, GitHub) without editing files. On Windows the saved keys are encrypted for your user account.

### 8. Sensible use of AI models
Each helper uses the model that suits its job: Azure OpenAI and Azure Anthropic do most of the work,
and Groq is a fallback whose free-tier limits AETHER respects automatically. Runaway use is stopped
by built-in limits and a circuit breaker.

### Smaller conveniences
- Ask **"any update?"** in the chat and get an instant status answer instead of a new job; a request
  to build or change something is always built.
- If you forget to list `- ` requirements, the chat reminds you, because they become the checks.
- **Resume** or **Cancel** a request that got stuck, right from the chat.
- See **the code FORGE wrote** and LEDGER's verdict inside the chat answer, and on the dashboard which
  checks were the builder's tests and which were LEDGER's own.
- Web research tools for documentation sites, PyPI packages and GitHub, used politely
  (robots.txt, rate limits, caching).
- The scheduler only starts work when the computer has enough CPU, memory and disk free.
- Command line: `aether serve` (everything plus the web pages), `aether status` (what is happening
  right now, in plain text), `aether run` (helpers only),
  `aether db upgrade` (database setup), `aether models reconcile-reservations` (tidy up after a crash).

## What it is not (yet)
AETHER is a working foundation with one proven end-to-end flow, not a finished autonomous system.
If research finds nothing to adopt, a request that lists your own `- ` requirements is built from
those requirements (still reviewed, built and checked); a request without them can end "blocked". The Build page and its access token are meant for one person on their own computer.
For the detailed, verified status see [dod-report.md](dod-report.md); for tips on asking well see
[writing-requests.md](writing-requests.md).

## Start it
```powershell
cd C:\Users\karti\dev\AETHER
$env:AETHER_API_PORT = "8765"
$env:AETHER_API_TOKEN = Get-Content data\demo_api_token
uv run aether serve
```
Then open `http://127.0.0.1:8765/dashboard/chat#token=<the token>` in your browser.
More: [first-run.md](first-run.md) · [chat-demo.md](chat-demo.md) · [architecture.md](architecture.md)

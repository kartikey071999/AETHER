# LEDGER-authored acceptance tests

## Problem

LEDGER verifies a capability by running FORGE's acceptance suite itself and mapping every
acceptance criterion to an executed test (by test name, by an explicit FORGE mapping, or by
reading the test code for the criterion's quoted values or a docstring that states it). All of
that evidence is written by the builder. A builder that writes weak tests (an `assert True` with
the right docstring, a test that checks a different input, a test that only checks the type of
the result) can still reach `VERIFIED`.

LEDGER is deliberately deterministic: no LLM call ever influences a verdict. Any test LEDGER
authors must therefore be derived mechanically from the criteria.

## Options considered

1. **LLM-written tests.** LEDGER asks a model to turn each criterion into a test. Covers the most
   criteria, but the verdict would depend on model output (non-deterministic, prompt-injectable
   through the criterion text and FORGE's code). Rejected: it breaks LEDGER's core guarantee.
2. **Property templates** (idempotence, round trip, "never raises"). Deterministic, but needs a
   classifier deciding which property a criterion states; free-text criteria make that a fuzzy
   NLP problem, and wrong guesses produce false failures. Deferred.
3. **Executable examples from quoted criteria (chosen).** Criteria often state concrete
   input/output examples: `converts 'HTTPServerError' to 'http_server_error'`. Those examples are
   requirements written by SCOUT/the user, not by FORGE, so checking them directly against FORGE's
   code is independent evidence. Extracting them is a small, fixed grammar; no model involved.

## Design

Pure rules live in `src/aether/agents/ledger/examples.py`; the agent only does I/O.

### Which criteria carry examples

A criterion contributes `(input, expected)` string pairs when it contains

- `'IN' -> 'OUT'`, `'IN' => 'OUT'`, or `'IN' becomes|gives|yields|returns|produces|outputs 'OUT'`;
- `returns|gives|yields|produces|outputs 'OUT' for|from|given|on 'IN'`; or
- `'IN' to|into|as 'OUT'` **and** a transformation verb elsewhere in the criterion (`convert`,
  `map`, `transform`, `turn`, `normalise`/`normalize`, `format`, `render`, `rewrite`,
  `translate`, `encode`, `decode`, `escape`, `slugify`, `change`, ...). The verb is required so
  `prints 'ok' to 'stdout'` is not mistaken for an example.

Quotes may be `'...'`, `"..."` or `` `...` ``. A criterion whose text outside the examples contains
a negation (`not`, `never`, `no`, `n't`, `without`, `cannot`, `rejects`, `raises`, `fails`) yields
no examples. All other criteria keep today's evidence rules unchanged.

### Which callable is checked

LEDGER never imports FORGE code. It reads FORGE's test files named in the suite (through the
`read_file` tool) and parses them with `ast`:

1. A FORGE-declared evidence item `{"entry_point": "package.module:function"}` wins.
2. Otherwise, the callable FORGE's tests call with the example's input as their single argument
   (`to_snake_case("HTTPServerError")`), resolved through the test file's absolute imports.
3. Otherwise, if FORGE's tests call exactly one imported, non-stdlib callable with a single string
   argument, that one.

If none (or more than one candidate) is found, the criterion is **unproven**: the run is at best
`INCONCLUSIVE`, never `VERIFIED`. Hiding the callable cannot be used to skip the check.

### Writing the checks: a narrow grant

LEDGER's `verification.run` action allows only `subprocess` and `file_read`. Writing the module
uses a separate action, `verification.author`, which allows only `file_write` and is listed only
for LEDGER. `SecurityPolicy.ledger_check_violation` confines it the same way the outbox is
confined. A LEDGER write is allowed only when all of these hold:

- the target is relative to the workspace (no absolute, drive, UNC or NUL paths) and has no `.`,
  `..` or empty segments;
- its parent directory is exactly `_ledger_checks` and that name appears once in the path;
- the file name matches `test_ledger_<12 lowercase hex>.py`;
- the path stays inside the task workspace and does not pass through a link; and
- it is a whole-file write (`append` false) of 1 byte to 256 KiB.

Every other LEDGER `file_write` is a `POLICY_VIOLATION` with a reason naming the failed rule, so
LEDGER cannot touch FORGE's sources, tests, `conftest.py` or anything else. No other agent may
write into a `_ledger_checks` directory, even one that has its own `file_write` grant. The policy
derives the LEDGER-only writers from the static agent definitions, so a permission override
cannot widen the grant. `file_write` needs no WARDEN review.

### How the checks run

- LEDGER renders a pytest module as text (example values embedded with `repr`) and writes it to
  `_ledger_checks/test_ledger_<run>.py` inside the task workspace.
- **FORGE's suite runs first**, unchanged, as its own WARDEN-reviewed `python -m pytest` process.
  The suite may not name anything under `_ledger_checks/`; such a suite is rejected as unsafe.
  When FORGE's own evidence does not verify, LEDGER stops there: no checks are written and no
  second approval is asked for.
- **LEDGER's checks then run in their own process**, with a second WARDEN approval. The
  working directory is `<workspace>/_ledger_checks`, and the argv depends only on the run id, so
  its hash is stable across review and restarts:

  ```
  python -P -m pytest -q -rfEsxXp --tb=short --color=no --rootdir=. -p no:cacheprovider
         --noconftest --disable-plugin-autoload --config-file=test_ledger_<run>.py
         test_ledger_<run>.py
  ```

  - `--noconftest` ignores every `conftest.py`, FORGE's and any planted in `_ledger_checks`.
  - `--disable-plugin-autoload` stops entry-point plugins from loading. The `run_process` tool
    cannot set environment variables, and LEDGER's subprocess environment is AETHER's own, so
    FORGE cannot set `PYTEST_ADDOPTS` or `PYTEST_PLUGINS`. This flag needs pytest 8.4 or newer;
    on older pytest it is a usage error, so the run is `INCONCLUSIVE` (fails closed).
  - `--config-file=<the generated module>` points pytest at a file with no `[pytest]` section.
    pytest then uses no ini options at all and never discovers FORGE's `pytest.ini`,
    `pyproject.toml`, `tox.ini` or `setup.cfg`, so FORGE cannot inject `addopts` or `-p` plugins.
  - `--rootdir=.` and `-p no:cacheprovider` keep rootdir and cache state inside the LEDGER
    directory; no `--lf`/`--ff` state from FORGE's runs can apply.
  - `-P` keeps the working directory off `sys.path`, so a planted `_ledger_checks/pytest.py`
    cannot replace pytest.
- Each check is one test (`test_ledger_cNN_eNN`) that imports the target inside the test, calls it
  with the input and asserts the result equals the expected string. An import error is a failing
  check, not an unproven one. The module puts the workspace root and FORGE's test directories on
  `sys.path` itself.
- The verdict needs **both runs clean**. FORGE's criteria mapping only considers FORGE's tests;
  a criterion with examples passes only if its FORGE evidence passed **and** every LEDGER check
  for it passed. Any failing LEDGER check makes the run `FAILED` even when FORGE's suite is green.
  A rejected LEDGER run, one whose pytest summary is missing (e.g. a usage error), or one whose
  output was truncated is `INCONCLUSIVE`. The test counts in the report are the sum of both runs;
  evidence records the checks module plus the second run's execution id, exit code and stdout
  path and hash.
- FORGE's parsed result is held in memory while the second approval is pending. If LEDGER
  restarts in between, FORGE's suite is run again on its still-valid approval before the checks
  run.
- If the module cannot be written (policy denial, or something squatting on `_ledger_checks`),
  the run is `INCONCLUSIVE`; it never silently falls back to FORGE-only evidence.

## What this does not cover

- Criteria without quoted examples (behavioural, performance, error-handling, "is idempotent",
  "rejects text input") are still proven only by FORGE's tests.
- Only string-in/string-out, single-argument, synchronous callables. Numbers, collections,
  multiple arguments, keyword arguments, exceptions, classes needing construction, CLIs, files and
  network behaviour are not checked.
- Only absolute imports of the test files named in the suite are followed; relative imports and
  callables reached through local variables are not resolved (the criterion becomes unproven).
- FORGE can still steer *which* callable is checked (a declared entry point, or a decoy called in
  its tests). The expected values come from the criteria, so a decoy must itself produce the
  required outputs; it cannot make a missing behaviour pass, but it can verify a function other
  than the one the capability ships.
- **The isolated run does not isolate FORGE's module from LEDGER's checks.** The check must
  import the module under test, so that module's import-time code still runs inside LEDGER's
  pytest process. A malicious module could monkeypatch pytest, `builtins` or its own return
  values at import time. The isolation removes FORGE's *configuration* (conftest, ini, plugins,
  cache), not FORGE's code. The threat model remains weak tests, not a malicious builder.
- `sitecustomize`, `usercustomize` and `.pth` files in the interpreter environment still run.
  They are outside the workspace and outside FORGE's write grant.
- Code in FORGE's own tests runs during FORGE's run and could create files under
  `_ledger_checks/` with Python I/O; the policy only governs agent `file_write` calls. Planted
  `conftest.py`, ini files and `pytest.py` there are neutralised by the flags above. A planted
  `test_ledger_*.py` is never collected because LEDGER names its single file.
- Each run leaves its generated module in `_ledger_checks/`. A FORGE suite that collects a whole
  directory containing it would also collect older LEDGER modules. Their results never count as
  evidence (LEDGER cases are excluded from FORGE's mapping), but they add to FORGE's test counts.
- The grant is static: `verification.author` lets LEDGER write a checks file in any task
  workspace, not only the one under verification. Content is bounded but not otherwise checked
  by the policy.

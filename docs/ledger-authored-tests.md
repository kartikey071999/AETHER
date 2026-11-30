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

### How the checks run

- LEDGER renders a pytest module as text (example values embedded with `repr`) and writes it with
  the `write_file` tool to `_ledger_checks/test_ledger_<run>.py` inside the task workspace. The
  directory is owned by LEDGER; FORGE's plan never targets it.
- The module is appended to FORGE's suite in the **same** `python -m pytest` argv (same flags,
  same WARDEN-approved sandboxed process, one approval). Whether the module is appended depends
  only on the criteria, so the operation hash stays stable across WARDEN review and restarts.
- Each check is one test (`test_ledger_cNN_eNN`) that imports the target inside the test, calls it
  with the input and asserts the result equals the expected string. An import error is a failing
  check, not an unproven one.
- FORGE's criteria mapping only considers FORGE's tests. A criterion with examples passes only if
  its FORGE evidence passed **and** every LEDGER check for it passed. Any failing LEDGER check
  makes the run `FAILED` even when FORGE's own suite is green.
- If the module cannot be written (for example the policy does not grant LEDGER `file_write`),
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
- The checks run in the same pytest process as FORGE's suite, so a hostile FORGE `conftest.py`
  (or plugin) could still tamper with results. The threat model here is weak tests, not a
  malicious builder; isolation from FORGE's conftest is a separate hardening task.
- Each run leaves its generated module in `_ledger_checks/`; a FORGE suite that collects the whole
  workspace would also collect older LEDGER modules.
- LEDGER needs `file_write` permission for this. The default policy grants the `verification.run`
  action only `subprocess` and `file_read`; until a narrow write grant for LEDGER lands, example
  criteria verify as `INCONCLUSIVE` in production.

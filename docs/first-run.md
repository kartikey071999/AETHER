# First run

Create the PostgreSQL database, set `DATABASE_URL` (or `AETHER_DATABASE_URL`) in
`.env`, and apply migrations with `uv run aether db upgrade`. No model credentials
are needed to start `uv run aether serve`.

Open the printed link. It appears only after the HTTP listener is ready and opens
**Setup** when no LLM provider is configured. With no `AETHER_API_TOKEN` configured,
the link carries a temporary admin token in its fragment; the page removes the
fragment and keeps the token in this browser tab's session storage. Otherwise,
enter your existing admin token and select **Connect**.

Enter credentials for Azure OpenAI, Azure AI Foundry (Anthropic), or Groq.
Azure providers require an HTTPS endpoint, key, and API version. Deployment/model
defaults remain `gpt-6-astra` and `claude-opus-4-8`. GitHub's optional token is for
web research, not an LLM provider. Select **Test** for a small live request (which
may incur provider charges), then **Save**. Tests time out after 15 seconds and
show only a success flag or error code. Continue to **Build** to submit work.

Blank inputs leave fields unchanged. **Clear saved override** removes a UI value
and falls back to `.env`; it does not erase environment credentials. Saved values
take precedence over `.env`, and inputs never display saved values. A mixed-source
provider is labelled `ui` if any field comes from the saved file.

Credentials are saved in `AETHER_DATA_DIR/credentials.json` (default
`data/credentials.json`) as `{"version": 2, "encryption": ..., "values": {...}}`.
On Windows every value is encrypted with DPAPI (current-user scope, with
app-specific entropy) and the file also gets an explicit current-user-only ACL
before anything is written. On other platforms values are not encrypted: the file
is marked `"encryption": "none"` and has mode 0600 (owner-only). Writes are atomic.
An older plaintext file is migrated to this format the first time it is loaded.
A value that cannot be decrypted (another Windows user, or the file copied to
another machine or platform) is treated as not configured, with a warning that
names only the fields, until it is re-entered on the Setup page. Protect the data
directory and backups; never commit or share this file. A permissions, encryption
or storage error fails the save rather than writing an unprotected fallback.

`aether serve` immediately swaps model clients and provider host permissions;
in-flight calls finish on the previous clients before they close. GitHub updates
also reach web research immediately. Environment-only setups continue to work.
Use a single serving process per data directory: standalone `aether api serve`
can save settings, but cannot reload a separate `aether run` process.

The default port remains 8000 (`AETHER_API_PORT` overrides it). If binding fails,
no agents start and the command exits nonzero. Keep the default loopback host;
use authenticated HTTPS before exposing the dashboard to another machine.
Credential file persistence and audit persistence are not a distributed
transaction: a reported audit failure after saving means the credentials are
already effective; check status before retrying.

## Interrupted model calls

If AETHER stops during a model call, that call's budget reservation stays in the ledger and
keeps counting against the budget until it is released. Two ways to release stale reservations:

- `uv run aether models reconcile-reservations --dry-run` lists the stale ones without changing
  anything; run it again without `--dry-run` to release them. `--older-than SECONDS` sets the age
  (default 3600). Values below 1200 are refused unless you add `--force`, because a live call's
  reservation could then be released.
- `AETHER_PROVIDER_RECONCILE_RESERVATIONS_ON_STARTUP=true` releases reservations older than 1200
  seconds (twice the 600-second maximum call timeout) when the runtime starts. It is off by default.

Each released reservation is recorded as a `provider.usage_recorded` event.


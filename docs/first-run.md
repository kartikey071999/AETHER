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

Credentials are plaintext JSON in `AETHER_DATA_DIR/credentials.json` (default
`data/credentials.json`), not encrypted. Writes are atomic; POSIX permissions are
user-only and Windows uses an explicit current-user ACL before writing. Protect
the data directory and backups; never commit or share this file. A permissions or
storage error fails the save rather than writing an unprotected fallback.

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

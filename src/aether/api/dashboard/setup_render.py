"""Setup markup contains labels only; credential metadata is fetched with the admin token."""

from aether.api.dashboard.render import esc, page_head
from aether.settings_store import PROVIDER_FIELDS

LABELS = {
    "azure_openai": "Azure OpenAI",
    "azure_anthropic": "Azure AI Foundry (Anthropic)",
    "groq": "Groq",
    "github": "GitHub (web research)",
}


def setup_page() -> str:
    cards = []
    for provider, fields in PROVIDER_FIELDS.items():
        inputs = "".join(
            f'<div class="setup-field"><label for="setup-{esc(name)}">{esc(name)}</label>'
            f'<input id="setup-{esc(name)}" name="{esc(name)}" type="password"'
            ' autocomplete="off" spellcheck="false" placeholder="Leave unchanged">'
            f'<span data-field-status="{esc(name)}" class="muted"></span>'
            f'<label class="setup-clear"><input type="checkbox" data-clear="{esc(name)}">'
            " Clear saved override (use environment fallback)</label></div>"
            for name in fields
        )
        cards.append(
            f'<form class="panel setup-card" data-provider="{esc(provider)}" autocomplete="off"'
            f' method="post" action="/setup/providers/{esc(provider)}">'
            f'<div class="panel-head"><h2>{esc(LABELS[provider])}</h2></div>'
            '<p class="setup-status" role="status">Authenticate to view configuration.</p>'
            f'{inputs}<div class="setup-actions"><button type="button" data-test>Test</button>'
            '<button type="submit">Save</button></div></form>'
        )
    return (
        page_head(
            "Setup", "Add a model provider, test the connection, then save to start building."
        )
        + '<section class="panel setup-auth"><label>Admin API token '
        '<input id="setup-token" type="password" autocomplete="off" spellcheck="false"></label>'
        '<button id="setup-connect" type="button">Connect</button>'
        '<button id="setup-forget" type="button">Forget token</button>'
        "<p>Only the admin token is kept in this browser tab. Provider credentials are never "
        "prefilled. Saved values override .env and take effect without restarting aether serve.</p>"
        '</section><div class="setup-grid">'
        + "".join(cards)
        + '</div><p><a href="/dashboard/chat">Continue to Build</a></p>'
    )

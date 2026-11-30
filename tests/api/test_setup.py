import asyncio
import json
import logging
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from aether.api.setup import probe
from aether.models.settings import ProviderSettings
from aether.observability.logging import JsonLinesFormatter
from aether.observability.redaction import redact_string
from aether.settings_store import PROVIDER_FIELDS, CredentialStore
from aether.storage.models import EventRecord

FAKE = "obviously-fake-opaque-ui-value"
AZURE = {
    "azure_openai_endpoint": "https://fake-azure.example.test",
    "azure_openai_key": FAKE,
    "openai_api_version": "2026-01-01",
}
ANTHROPIC = {
    "anthropic_endpoint": "https://fake-foundry.example.test/anthropic",
    "anthropic_api_key": FAKE,
    "anthropic_api_version": "2023-06-01",
}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/setup/providers"),
        ("put", "/setup/providers/groq"),
        ("post", "/setup/providers/groq/test"),
    ],
)
def test_all_setup_api_routes_require_admin(client, method, path, admin_headers):
    call = getattr(client, method)
    options = {} if method == "get" else {"json": {"groq_api_key": FAKE}}
    assert call(path, **options).status_code == 401
    assert call(path, headers={"Authorization": "Bearer wrong"}, **options).status_code == 401
    client.app.state.services.settings.api_token = None
    assert call(path, headers=admin_headers, **options).status_code == 503


def test_save_metadata_events_and_redaction(client, admin_headers, caplog):
    caplog.set_level(logging.INFO)
    response = client.put("/setup/providers/azure_openai", json=AZURE, headers=admin_headers)
    assert response.status_code == 200
    expected = {
        "configured": True,
        "source": "ui",
        "fields": {name: True for name in AZURE},
    }
    assert response.json()["azure_openai"] == expected
    assert client.get("/setup/providers", headers=admin_headers).json()["azure_openai"] == expected
    api = client.app.state.services
    assert FAKE in api._secret_values
    assert api.sanitize(f"Unexpected output {FAKE}") == "Unexpected output ***"
    assert redact_string(FAKE) == "***"
    record = logging.makeLogRecord({"msg": f"Unexpected {FAKE}", "levelno": logging.ERROR})
    assert FAKE not in JsonLinesFormatter().format(record)

    async def events():
        async with api.database.sessions() as session:
            return [
                (row.category, row.payload)
                for row in await session.scalars(
                    select(EventRecord).where(
                        EventRecord.event_type == "settings.credentials_changed"
                    )
                )
            ]

    rows = client.portal.call(events)
    assert rows[0][0] == "security"
    assert rows[0][1]["provider"] == "azure_openai"
    assert rows[0][1]["fields_set"] == sorted(AZURE)
    for value in AZURE.values():
        assert value not in response.text + caplog.text + json.dumps(rows)
    assert not any(value in client.get("/dashboard/setup").text for value in AZURE.values())


def test_clear_returns_to_env_and_patch_preserves_other_fields(client, admin_headers, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "obviously-fake-env-value")
    api = client.app.state.services
    api.setup.base = ProviderSettings(mock=False)
    assert (
        client.put(
            "/setup/providers/groq", json={"groq_api_key": FAKE}, headers=admin_headers
        ).json()["groq"]["source"]
        == "ui"
    )
    assert (
        client.put("/setup/providers/azure_openai", json=AZURE, headers=admin_headers).status_code
        == 200
    )
    response = client.put("/setup/providers/groq", json={"groq_api_key": ""}, headers=admin_headers)
    assert response.json()["groq"] == {
        "configured": True,
        "source": "env",
        "fields": {"groq_api_key": True},
    }
    assert response.json()["azure_openai"]["configured"]
    assert api.provider_settings.groq_api_key.get_secret_value() == "obviously-fake-env-value"
    assert "groq_api_key" not in CredentialStore(api.settings.data_dir).load()
    assert redact_string(FAKE) == "***"


@pytest.mark.parametrize(
    "values",
    [
        {"azure_openai_endpoint": "http://example.test"},
        {"azure_openai_endpoint": "https://user:password@example.test"},
        {"azure_openai_endpoint": "https://example.test?key=secret"},
        {"azure_openai_endpoint": "https://example.test:99999"},
        {"azure_openai_endpoint": "https://example.test/" + "a" * 2048},
        {"azure_openai_endpoint": "https://example.test/\n"},
        {"azure_openai_key": "short"},
        {"azure_openai_key": "x" * 513},
        {"azure_openai_key": "fake\ncredential"},
        {"openai_api_version": "bad version!"},
        {"openai_api_version": "v" * 33},
        {"groq_api_key": FAKE},
        {"azure_openai_key": None},
    ],
)
def test_validation_rejects_invalid_or_foreign_fields(client, admin_headers, values):
    for suffix, method in (("", client.put), ("/test", client.post)):
        response = method(
            "/setup/providers/azure_openai" + suffix, json=values, headers=admin_headers
        )
        assert response.status_code == 422
        assert FAKE not in response.text
    assert not client.app.state.services.setup.store.path.exists()


def test_store_failure_does_not_publish(client, admin_headers, monkeypatch):
    from aether.settings_store import CredentialStoreError

    api = client.app.state.services
    previous = api.provider_settings

    def fail(values):
        raise CredentialStoreError("Cannot write")

    monkeypatch.setattr(api.setup.store, "write", fail)
    response = client.put(
        "/setup/providers/groq", json={"groq_api_key": FAKE}, headers=admin_headers
    )
    assert response.status_code == 503
    assert api.provider_settings is previous


def test_probe_api_uses_unsaved_candidates_and_does_not_save(client, admin_headers, monkeypatch):
    import aether.api.setup as module

    mock = AsyncMock(return_value={"ok": True, "latency_ms": 1, "error_code": None})
    monkeypatch.setattr(module, "probe", mock)
    response = client.post("/setup/providers/azure_openai/test", json=AZURE, headers=admin_headers)
    assert response.json() == {"ok": True, "latency_ms": 1, "error_code": None}
    assert mock.call_args.args[1]["azure_openai_key"].get_secret_value() == FAKE
    assert not client.app.state.services.setup.store.path.exists()


@pytest.mark.parametrize(
    ("provider", "values", "path", "method"),
    [
        ("azure_openai", AZURE, "/openai/deployments/gpt-6-astra/chat/completions", "POST"),
        ("azure_anthropic", ANTHROPIC, "/anthropic/v1/messages", "POST"),
        ("groq", {"groq_api_key": FAKE}, "/openai/v1/models", "GET"),
        ("github", {"AETHER_WEB_GITHUB_TOKEN": FAKE}, "/rate_limit", "GET"),
    ],
)
async def test_probe_transport_and_exact_minimal_requests(provider, values, path, method):
    seen = []

    async def handle(request):
        seen.append(request)
        assert request.method == method and request.url.path == path
        assert request.extensions["timeout"]["read"] == 15
        if provider == "azure_openai":
            assert json.loads(request.content)["max_completion_tokens"] == 16
            assert request.url.params["api-version"] == AZURE["openai_api_version"]
            assert request.headers["api-key"] == FAKE
        elif provider == "azure_anthropic":
            assert json.loads(request.content)["model"] == "claude-opus-4-8"
            assert request.headers["x-api-key"] == FAKE
        return httpx.Response(200, json={"secret_upstream_body": FAKE})

    result = await probe(
        provider,
        {k: SecretStr(v) for k, v in values.items()},
        transport=httpx.MockTransport(handle),
    )
    assert result["ok"] and result["error_code"] is None
    assert len(seen) == 1 and FAKE not in json.dumps(result)


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "authentication_failed"),
        (403, "authentication_failed"),
        (429, "rate_limited"),
        (500, "http_500"),
        (302, "http_302"),
    ],
)
async def test_probe_errors_never_return_upstream_bodies_or_follow_redirects(status, code):
    calls = []

    def handle(request):
        calls.append(request)
        return httpx.Response(status, text=FAKE, headers={"Location": "https://other.example.test"})

    result = await probe(
        "groq", {"groq_api_key": SecretStr(FAKE)}, transport=httpx.MockTransport(handle)
    )
    assert result["error_code"] == code and not result["ok"]
    assert len(calls) == 1 and FAKE not in json.dumps(result)


async def test_probe_timeout_is_classified_without_exception_text():
    def handle(request):
        raise httpx.ReadTimeout(FAKE, request=request)

    result = await probe(
        "groq", {"groq_api_key": SecretStr(FAKE)}, transport=httpx.MockTransport(handle)
    )
    assert result["error_code"] == "timeout" and not result["ok"]


async def test_probe_has_a_total_deadline(monkeypatch):
    deadline = asyncio.timeout
    limits = []

    def timeout(seconds):
        limits.append(seconds)
        return deadline(0.01)

    async def handle(request):
        await asyncio.sleep(60)
        return httpx.Response(200)

    monkeypatch.setattr(asyncio, "timeout", timeout)
    result = await probe(
        "groq", {"groq_api_key": SecretStr(FAKE)}, transport=httpx.MockTransport(handle)
    )
    assert limits == [15] and result["error_code"] == "timeout"


def test_concurrent_saves_preserve_each_provider(client):
    api = client.app.state.services

    async def save_both():
        await asyncio.gather(
            api.setup.save("groq", {"groq_api_key": SecretStr(FAKE)}),
            api.setup.save("github", {"AETHER_WEB_GITHUB_TOKEN": SecretStr(FAKE + "-github")}),
        )

    client.portal.call(save_both)
    saved = api.setup.store.load()
    assert saved["groq_api_key"] == SecretStr(FAKE)
    assert saved["AETHER_WEB_GITHUB_TOKEN"] == SecretStr(FAKE + "-github")


def test_audit_failure_reports_saved_state_explicitly(client, admin_headers, monkeypatch):
    from aether.observability.recorder import EventWriteError

    api = client.app.state.services
    monkeypatch.setattr(api.setup, "_event", AsyncMock(side_effect=EventWriteError("fake failure")))
    response = client.put(
        "/setup/providers/groq", json={"groq_api_key": FAKE}, headers=admin_headers
    )
    assert response.status_code == 503
    assert "Credentials saved; audit persistence failed" == response.json()["detail"]
    assert api.setup.store.load()["groq_api_key"] == SecretStr(FAKE)
    assert client.get("/setup/providers", headers=admin_headers).json()["groq"]["configured"]


def test_setup_page_csp_empty_passwords_first_nav_and_build_banner(client, monkeypatch):
    import aether.api.dashboard.setup_render as module

    api = client.app.state.services
    api.provider_settings = ProviderSettings(mock=False)
    monkeypatch.setitem(module.LABELS, "groq", '<script>alert("fake")</script>')
    response = client.get("/dashboard/setup")
    assert response.status_code == 200
    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert 'method="post" action="/setup/providers/groq"' in response.text
    assert "<script>alert" not in response.text and "&lt;script&gt;" in response.text
    for fields in PROVIDER_FIELDS.values():
        for field in fields:
            assert f'name="{field}" type="password" autocomplete="off"' in response.text
    assert 'value="' not in response.text
    nav = response.text.split('<nav class="nav"', 1)[1].split("</nav>")[0]
    assert nav.index("/dashboard/setup") < nav.index("/dashboard/chat")
    assert "Open Setup" in client.get("/dashboard/chat").text
    api.provider_settings = ProviderSettings(mock=True)
    assert "Open Setup" not in client.get("/dashboard/chat").text
    script = client.get("/dashboard/static/setup.js").text
    assert "sessionStorage" in script and "createTextNode" in script
    assert "innerHTML" not in script and "localStorage" not in script

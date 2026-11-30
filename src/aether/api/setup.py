"""Admin-only credential metadata, atomic saves, and bounded operator-initiated probes."""

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Annotated
from uuid import uuid4

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import SecretStr

from aether.api.services import ApiServices, Services, require_admin
from aether.models.settings import ProviderSettings
from aether.observability.events import build_event
from aether.observability.recorder import EventRecorder, EventWriteError
from aether.settings_store import (
    PROVIDER_FIELDS,
    CredentialStore,
    CredentialStoreError,
    validate_fields,
)
from aether.tools.web import WebSettings

if TYPE_CHECKING:
    from aether.runtime.bootstrap import Runtime

setup = APIRouter(prefix="/setup", dependencies=[Depends(require_admin)])
Candidate = Annotated[dict[str, SecretStr], Body()]
_logger = logging.getLogger("aether.security.setup")


class ProviderSetup:
    def __init__(self, api: ApiServices, runtime: "Runtime | None" = None) -> None:
        self.api = api
        self.runtime = runtime
        self.store = CredentialStore(api.settings.data_dir)
        self.saved = self.store.load()
        self.base = runtime.provider_base if runtime is not None else api.provider_settings
        assert isinstance(self.base, ProviderSettings)
        self.web_base = runtime.web_base if runtime is not None else WebSettings()
        self.web = runtime.web_settings if runtime is not None else self.web_base.model_copy()
        self.lock = asyncio.Lock()
        self.recorder = runtime.recorder if runtime is not None else EventRecorder()
        self.aggregate_id = uuid4()
        self._publish(self.saved)

    def _publish(self, values: dict[str, SecretStr]) -> None:
        self.saved = values
        self.api.provider_settings = self.base.with_credentials(values)
        self.web.github_token = values.get("AETHER_WEB_GITHUB_TOKEN", self.web_base.github_token)
        self.api.register_secrets(
            [
                *values.values(),
                self.web.github_token,
                *(
                    value
                    for name in type(self.api.provider_settings).model_fields
                    if isinstance(value := getattr(self.api.provider_settings, name), SecretStr)
                ),
            ]
        )

    def effective(self, values: dict[str, SecretStr]) -> dict[str, SecretStr]:
        providers = self.base.with_credentials(values)
        effective = {
            name: value
            for fields in PROVIDER_FIELDS.values()
            for name in fields
            if isinstance(value := getattr(providers, name, None), SecretStr)
        }
        github = values.get("AETHER_WEB_GITHUB_TOKEN", self.web_base.github_token)
        if github is not None:
            effective["AETHER_WEB_GITHUB_TOKEN"] = github
        return effective

    def metadata(self) -> dict:
        effective = self.effective(self.saved)
        return {
            provider: {
                "configured": all(name in effective for name in fields),
                "source": (
                    "ui"
                    if any(name in self.saved for name in fields)
                    else "env"
                    if any(name in effective for name in fields)
                    else None
                ),
                "fields": {name: name in effective for name in fields},
            }
            for provider, fields in PROVIDER_FIELDS.items()
        }

    def candidate(self, provider: str, values: dict[str, SecretStr]) -> dict[str, SecretStr]:
        if provider not in PROVIDER_FIELDS:
            raise HTTPException(404, "Unknown provider")
        try:
            validate_fields(provider, values)
        except ValueError:
            raise HTTPException(422, "Invalid provider fields") from None
        self.api.register_secrets(list(values.values()))
        merged = dict(self.saved)
        for name, value in values.items():
            if value.get_secret_value() == "":
                merged.pop(name, None)
            else:
                merged[name] = value
        return merged

    async def _event(self, name: str, payload: dict) -> None:
        await self.recorder.record(
            self.api.database.sessions,
            build_event(
                name,
                source="api.setup",
                actor="API",
                aggregate_type="settings",
                aggregate_id=self.aggregate_id,
                payload=payload,
            ),
        )

    async def save(self, provider: str, values: dict[str, SecretStr]) -> None:
        async with self.lock:
            merged = self.candidate(provider, values)
            models = self.runtime.models if self.runtime is not None else None
            try:
                if models is not None and provider != "github":
                    await models.reload(
                        self.base.with_credentials(merged),
                        before_swap=lambda: self.store.write(merged),
                    )
                else:
                    self.store.write(merged)
            except CredentialStoreError:
                _logger.error("Credential save failed")
                raise HTTPException(
                    503, "Credential store is unavailable; changes not saved"
                ) from None
            self._publish(merged)
            try:
                await self._event(
                    "settings.credentials_changed",
                    {
                        "provider": provider,
                        "fields_set": sorted(set(merged) & set(PROVIDER_FIELDS[provider])),
                        "action": "updated",
                    },
                )
                if models is not None and provider != "github":
                    await self._event("runtime.models_reloaded", await models.initialized_payload())
            except EventWriteError:
                _logger.error("Credentials saved but audit persistence failed")
                raise HTTPException(503, "Credentials saved; audit persistence failed") from None


def _metadata(api: ApiServices) -> JSONResponse:
    # This closed schema contains ONLY booleans and fixed names, not secret-bearing values.
    # Generic API redaction would otherwise replace e.g. groq_api_key: true with "***".
    return JSONResponse(api.setup.metadata(), headers={"Cache-Control": "no-store"})


@setup.get("/providers")
async def providers(api: Services) -> JSONResponse:
    return _metadata(api)


@setup.put("/providers/{provider}")
async def save_provider(provider: str, values: Candidate, api: Services) -> JSONResponse:
    # Finish the serialized file/publication/audit sequence even if the browser disconnects.
    operation = asyncio.create_task(api.setup.save(provider, values))
    try:
        await asyncio.shield(operation)
    except asyncio.CancelledError:
        await operation
        raise
    return _metadata(api)


async def probe(
    provider: str,
    values: dict[str, SecretStr],
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    started = time.monotonic()
    error = None
    if not all(name in values for name in PROVIDER_FIELDS[provider]):
        error = "not_configured"
    else:

        def raw(name: str) -> str:
            return values[name].get_secret_value()

        method, params, body = "GET", None, None
        if provider == "azure_openai":
            method = "POST"
            url = (
                raw("azure_openai_endpoint").rstrip("/")
                + "/openai/deployments/gpt-6-astra/chat/completions"
            )
            params = {"api-version": raw("openai_api_version")}
            headers = {"api-key": raw("azure_openai_key")}
            body = {
                "messages": [{"role": "user", "content": "Reply with ok."}],
                "max_completion_tokens": 16,
            }
        elif provider == "azure_anthropic":
            method = "POST"
            url = raw("anthropic_endpoint").rstrip("/") + "/v1/messages"
            headers = {
                "x-api-key": raw("anthropic_api_key"),
                "anthropic-version": raw("anthropic_api_version"),
            }
            body = {
                "model": "claude-opus-4-8",
                "max_tokens": 16,
                "messages": [{"role": "user", "content": "Reply with ok."}],
            }
        elif provider == "groq":
            url = "https://api.groq.com/openai/v1/models"
            headers = {"Authorization": f"Bearer {raw('groq_api_key')}"}
        else:
            url = "https://api.github.com/rate_limit"
            headers = {
                "Authorization": f"Bearer {raw('AETHER_WEB_GITHUB_TOKEN')}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "AETHER-setup",
            }
        try:
            async with (
                asyncio.timeout(15),
                httpx.AsyncClient(
                    timeout=15, follow_redirects=False, trust_env=False, transport=transport
                ) as client,
                client.stream(method, url, headers=headers, params=params, json=body) as response,
            ):
                if not response.is_success:
                    error = (
                        "authentication_failed"
                        if response.status_code in (401, 403)
                        else "rate_limited"
                        if response.status_code == 429
                        else f"http_{response.status_code}"
                    )
        except (TimeoutError, httpx.TimeoutException):
            error = "timeout"
        except httpx.HTTPError:
            error = "connection_failed"
        except (ValueError, UnicodeError):
            error = "invalid_configuration"
    return {
        "ok": error is None,
        "latency_ms": round((time.monotonic() - started) * 1000),
        "error_code": error,
    }


@setup.post("/providers/{provider}/test")
async def test_provider(
    provider: str,
    api: Services,
    values: Annotated[dict[str, SecretStr] | None, Body()] = None,
) -> JSONResponse:
    merged = api.setup.candidate(provider, values or {})
    result = await probe(provider, api.setup.effective(merged))
    return api.response(result)

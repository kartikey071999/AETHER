"""Process-wide model services built once at startup and injected into every agent context."""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import SecretStr

from aether.agents.base import AgentContext
from aether.communication.messages import AgentId
from aether.config import AetherSettings
from aether.models import (
    AzureAnthropicProvider,
    AzureOpenAIProvider,
    BudgetGuard,
    CompletionRequest,
    CompletionResponse,
    GroqProvider,
    MockProvider,
    ModelProvider,
    ModelRouter,
    NoModelAvailable,
    OllamaProvider,
    ProviderSettings,
    provider_hosts,
)
from aether.models.assignment import DEFAULT_ASSIGNMENT
from aether.models.facade import AgentModels, ModelCallContext, ModelUnavailable
from aether.models.governor import ModelGovernor
from aether.observability.recorder import EventRecorder
from aether.observability.redaction import register_secrets
from aether.security import PermissionService
from aether.storage.repositories.provider_usage import AgentModelUsage, ProviderUsageRepository

OLLAMA = "ollama"
# Their daily request/token caps are an internal safety net, so status shows no usage or budget.
UNDISPLAYED_BUDGETS = frozenset({"azure_openai", "azure_anthropic"})


@dataclass(frozen=True, slots=True)
class ProviderUsage:
    """One UTC day of recorded usage against the configured daily caps (``None`` = uncapped)."""

    requests: int
    tokens: int
    cost_usd: Decimal
    max_requests: int | None
    max_tokens: int | None
    max_cost_usd: float | None


@dataclass(frozen=True, slots=True)
class ProviderStatus:
    """Non-secret facts about one provider; never carries endpoints or credentials."""

    name: str
    configured: bool
    available: bool
    models: tuple[str, ...]
    usage: ProviderUsage | None = None


@dataclass(frozen=True, slots=True)
class AssignedModel:
    rank: int
    label: str
    available: bool


@dataclass(frozen=True, slots=True)
class AgentModelStatus:
    """One agent's ranked model assignment and today's calls per provider/model."""

    agent: str
    assignments: tuple[AssignedModel, ...]
    usage: tuple[AgentModelUsage, ...] = ()


def allowlist_hosts(provider_settings: ProviderSettings) -> frozenset[str]:
    """Hosts to merge into the security allowlist; offline mock runs need none."""
    return frozenset() if provider_settings.mock else provider_hosts(provider_settings)


def build_providers(
    provider_settings: ProviderSettings, permissions: PermissionService
) -> list[ModelProvider]:
    """Every provider, configured or not (constructing one never contacts the network)."""
    if provider_settings.mock:
        return [MockProvider()]
    return [
        OllamaProvider(provider_settings, permissions),
        GroqProvider(provider_settings, permissions),
        AzureAnthropicProvider(provider_settings, permissions),
        AzureOpenAIProvider(provider_settings, permissions),
    ]


@dataclass(slots=True)
class _Generation:
    router: ModelRouter
    settings: ProviderSettings
    active: int = 0
    drained: asyncio.Event = field(default_factory=asyncio.Event)

    def __post_init__(self) -> None:
        self.drained.set()


@dataclass(slots=True)
class ModelServices:
    """One provider set, one budget guard and one router shared by the whole process."""

    settings: ProviderSettings
    providers: tuple[ModelProvider, ...]
    budgets: BudgetGuard
    router: ModelRouter
    usage: ProviderUsageRepository
    max_concurrent_llm_requests: int
    governor: ModelGovernor
    closed: bool = field(default=False)
    permissions: PermissionService | None = None
    update_hosts: Callable[[frozenset[str]], None] | None = None
    _generation: _Generation = field(init=False)
    _retired: list[_Generation] = field(default_factory=list)
    _closing: list[asyncio.Task[None]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._generation = _Generation(self.router, self.settings)

    @asynccontextmanager
    async def _lease(self) -> AsyncIterator[_Generation]:
        if self.closed:
            raise RuntimeError("Model services are closed")
        generation = self._generation
        generation.active += 1
        generation.drained.clear()
        try:
            yield generation
        finally:
            generation.active -= 1
            if generation.active == 0:
                generation.drained.set()

    def _publish_hosts(self) -> None:
        if self.update_hosts is not None:
            hosts = allowlist_hosts(self.settings)
            for generation in self._retired:
                hosts |= allowlist_hosts(generation.settings)
            self.update_hosts(hosts)

    async def _retire(self, generation: _Generation) -> None:
        await generation.drained.wait()
        try:
            await generation.router.aclose()
        except Exception:
            logging.getLogger("aether.error.models").error("Retired model client shutdown failed")
            raise
        finally:
            self._retired.remove(generation)
            self._publish_hosts()

    async def reload(
        self,
        provider_settings: ProviderSettings,
        *,
        before_swap: Callable[[], None] = lambda: None,
    ) -> None:
        """Publish without yielding; existing facade calls finish on their leased router."""
        if self.closed:
            raise RuntimeError("Model services are closed")
        if self.permissions is None:
            raise RuntimeError("Reload requires runtime provider permissions")
        register_secrets(
            value
            for name in type(provider_settings).model_fields
            if isinstance(value := getattr(provider_settings, name), SecretStr)
        )
        providers = tuple(build_providers(provider_settings, self.permissions))
        router = ModelRouter(
            providers,
            self.budgets,
            max_concurrent_llm_requests=self.max_concurrent_llm_requests,
            semaphore=self.router.semaphore,
        )
        router.settings = provider_settings
        try:
            before_swap()
        except BaseException:
            await router.aclose()
            raise
        self._retired.append(self._generation)
        self.settings = provider_settings
        self.providers = providers
        self.router = router
        self._generation = _Generation(router, provider_settings)
        self._publish_hosts()
        self._closing.append(asyncio.create_task(self._retire(self._retired[-1])))

    def context_for(self, agent_id: AgentId, base: AgentContext) -> AgentContext:
        """``base`` plus a completion facade bound to ``agent_id``."""
        return replace(
            base,
            models=AgentModels(agent_id, self._complete, report_unusable=self._report_unusable),
        )

    async def _complete(self, request: CompletionRequest) -> CompletionResponse:
        # Agents may not import the router, so its failure is re-raised as a facade type.
        async with self._lease() as generation:
            try:
                return await self.governor.complete(
                    request,
                    lambda routed, spend: generation.router.complete(routed, spend=spend),
                )
            except NoModelAvailable as error:
                raise ModelUnavailable(error.reasons) from None

    async def _report_unusable(self, agent_id: AgentId, ctx: ModelCallContext, reason: str) -> None:
        await self.governor.report_unusable(agent_id, ctx, reason)

    def contexts_for(
        self, agent_ids: Sequence[AgentId], base: AgentContext
    ) -> dict[AgentId, AgentContext]:
        return {agent_id: self.context_for(agent_id, base) for agent_id in agent_ids}

    async def describe(self) -> list[ProviderStatus]:
        """Configuration facts only: no network, no secrets."""
        async with self._lease() as generation:
            return await self._describe(generation)

    async def _describe(self, generation: _Generation) -> list[ProviderStatus]:
        statuses = []
        for provider in generation.router.providers:
            configured = provider.available()
            if provider.name == OLLAMA:
                # Installed models are only known after discovery; report what is declared.
                names = tuple(sorted(generation.settings.ollama_models)) if configured else ()
            else:
                names = tuple(model.name for model in await provider.list_models())
            statuses.append(
                ProviderStatus(
                    name=provider.name,
                    configured=configured,
                    available=configured and bool(names),
                    models=names,
                )
            )
        return statuses

    async def assignments(self) -> list[AgentModelStatus]:
        """Every agent's ranked assignment, marking entries no configured provider offers."""
        offered: set[str] = set()
        for status in await self.describe():
            if status.available:
                offered.update(f"{status.name}/{model}" for model in status.models)
        agents = [agent.value for agent in AgentId]
        if DEFAULT_ASSIGNMENT in self.settings.model_assignment:
            agents.append(DEFAULT_ASSIGNMENT)
        return [
            AgentModelStatus(
                agent=agent,
                assignments=tuple(
                    AssignedModel(rank, entry.label(), entry.key in offered)
                    for rank, entry in enumerate(self.settings.assignments(agent), start=1)
                ),
            )
            for agent in agents
        ]

    async def agent_status(self, *, now: datetime | None = None) -> list[AgentModelStatus]:
        """``assignments`` plus today's recorded calls per agent and provider/model."""
        current = (now or datetime.now(UTC)).astimezone(UTC)
        day = current.replace(hour=0, minute=0, second=0, microsecond=0)
        rows = await self.usage.usage_by_agent(since=day, until=day + timedelta(days=1))
        statuses = await self.assignments()
        known = {status.agent for status in statuses}
        extra = sorted({row.agent for row in rows} - known)
        statuses += [AgentModelStatus(agent=agent, assignments=()) for agent in extra]
        return [
            replace(status, usage=tuple(row for row in rows if row.agent == status.agent))
            for status in statuses
        ]

    async def status(self, *, now: datetime | None = None) -> list[ProviderStatus]:
        """``describe`` plus today's recorded usage against each displayed provider budget."""
        current = (now or datetime.now(UTC)).astimezone(UTC)
        day = current.replace(hour=0, minute=0, second=0, microsecond=0)
        statuses = []
        for status in await self.describe():
            if status.name in UNDISPLAYED_BUDGETS:
                statuses.append(status)
                continue
            policy = self.settings.budgets.get(status.name)
            async with self.usage.transaction() as session:
                totals = await self.usage.totals_in(
                    session, provider=status.name, since=day, until=day + timedelta(days=1)
                )
            statuses.append(
                replace(
                    status,
                    usage=ProviderUsage(
                        requests=totals.requests,
                        tokens=totals.tokens,
                        cost_usd=totals.cost_usd,
                        max_requests=policy.max_requests_per_day if policy else 0,
                        max_tokens=policy.max_tokens_per_day if policy else 0,
                        max_cost_usd=policy.max_cost_usd_per_day if policy else 0,
                    ),
                )
            )
        return statuses

    async def initialized_payload(self) -> dict[str, Any]:
        """Non-secret facts for ``runtime.models_initialized``: names, availability and counts."""
        statuses = await self.describe()
        return {
            "mock": bool(self.settings.mock),
            "providers": [
                {
                    "name": status.name,
                    "configured": status.configured,
                    "available": status.available,
                    "model_count": len(status.models),
                }
                for status in statuses
            ],
            "model_count": sum(len(status.models) for status in statuses),
            "max_concurrent_llm_requests": self.max_concurrent_llm_requests,
        }

    async def aclose(self) -> None:
        """Close the router and every provider client exactly once."""
        if self.closed:
            return
        self.closed = True
        self._retired.append(self._generation)
        self._closing.append(asyncio.create_task(self._retire(self._generation)))
        results = await asyncio.gather(*self._closing, return_exceptions=True)
        errors = [result for result in results if isinstance(result, Exception)]
        if errors:
            raise ExceptionGroup("Model client shutdown failed", errors)


def build_model_services(
    provider_settings: ProviderSettings,
    settings: AetherSettings,
    permissions: PermissionService,
    usage: ProviderUsageRepository,
    recorder: EventRecorder,
    *,
    providers: Sequence[ModelProvider] | None = None,
) -> ModelServices:
    """Construct the only budget guard and router of the process."""
    chosen = tuple(
        providers if providers is not None else build_providers(provider_settings, permissions)
    )
    budgets = BudgetGuard(usage, provider_settings, recorder)
    router = ModelRouter(
        chosen,
        budgets,
        max_concurrent_llm_requests=settings.max_concurrent_llm_requests,
    )
    return ModelServices(
        settings=provider_settings,
        providers=chosen,
        budgets=budgets,
        router=router,
        usage=usage,
        max_concurrent_llm_requests=settings.max_concurrent_llm_requests,
        governor=ModelGovernor(provider_settings, sessions=usage.sessions, recorder=recorder),
        permissions=permissions,
    )

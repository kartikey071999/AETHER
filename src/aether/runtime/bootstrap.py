"""Assemble the runtime from settings: logging, durable events, spool replay, and the engine."""

import asyncio
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from aether.agents.base import BaseAgent
from aether.agents.factory import build_agents, runtime_agent_options
from aether.communication.messages import AgentId
from aether.config import AetherSettings
from aether.models import ModelProvider, ProviderSettings
from aether.models.budgets import reconcile_on_startup
from aether.observability.logging import configure_logging
from aether.observability.recorder import EventRecorder
from aether.observability.redaction import register_secrets
from aether.observability.retention import RetentionResult, apply_retention
from aether.observability.spool import EventSpool, ReplayResult
from aether.runtime.engine import Engine, EngineLimits, ResourceSnapshotter
from aether.runtime.models import ModelServices, allowlist_hosts, build_model_services
from aether.runtime.resource_monitor import ResourceMonitor
from aether.runtime.scheduler import Scheduler, SchedulerPolicy
from aether.runtime.security import SecurityServices, build_security_policy, build_security_services
from aether.security.policy import SecuritySettings
from aether.settings_store import CredentialStore
from aether.skills import SkillRegistry, builtin_skills
from aether.storage.database import Database
from aether.storage.repositories.provider_usage import ProviderUsageRepository
from aether.tools.web import WebSettings
from aether.workflows.engine import WorkflowEngine

_LOGGER = logging.getLogger("aether.error.runtime")
_RESERVATION_LOGGER = logging.getLogger("aether.models")


def spool_path(settings: AetherSettings) -> Path:
    return settings.data_dir / "spool" / "events.jsonl"


def agent_services(
    settings: AetherSettings,
    scheduler_policy: SchedulerPolicy,
    monitor: ResourceSnapshotter,
    agent_ids: Iterable[AgentId],
) -> dict[AgentId, dict[str, Any]]:
    """Per-agent `ctx.services` beyond the shared security/model services.

    Only what each agent reads: ORCHESTR's scheduling inputs and MUSE's settings. WARDEN's
    approvals/policy come from `SecurityServices`, and ORCHESTR's `task_control` from the engine.
    """
    from datetime import timedelta

    from aether.agents.muse import MuseSettings
    from aether.agents.orchestr.limits import LIMITS_SERVICE

    services: dict[AgentId, dict[str, Any]] = {
        AgentId.ORCHESTR: {
            "resource_monitor": monitor,
            "scheduler_policy": scheduler_policy,
            "disk_path": settings.data_dir,
            LIMITS_SERVICE: settings.orchestr,
        },
        AgentId.MUSE: {
            "muse_settings": MuseSettings(
                data_dir=settings.data_dir,
                dedupe_window=timedelta(minutes=settings.muse_dedupe_window_minutes),
            )
        },
    }
    present = set(agent_ids)
    return {agent_id: values for agent_id, values in services.items() if agent_id in present}


@dataclass(slots=True)
class Runtime:
    """Everything one `aether run` process owns; `start` must precede accepting any work."""

    settings: AetherSettings
    database: Database
    recorder: EventRecorder
    engine: Engine
    security: SecurityServices
    models: ModelServices | None = None
    provider_base: ProviderSettings | None = None
    web_settings: WebSettings = field(default_factory=WebSettings)
    web_base: WebSettings = field(default_factory=WebSettings)
    workflows: WorkflowEngine | None = None
    spool_replay: ReplayResult | None = None
    retention: RetentionResult | None = None
    started: bool = field(default=False)

    async def start(self) -> None:
        """Configure logging, apply retention, replay the spool, then start the engine."""
        settings = self.settings
        configure_logging(
            settings.log_dir,
            max_bytes=settings.log_max_bytes,
            backup_count=max(1, settings.log_backup_count),
        )
        self.retention = apply_retention(
            settings.log_dir,
            archive_after_days=settings.log_retention_days,
            delete_archives_after_days=settings.log_retention_days,
        )
        spool = self.recorder.spool
        if spool is not None:
            self.spool_replay = await spool.replay(self.database.sessions)
            if self.spool_replay.failed:
                _LOGGER.error(
                    "Event spool entries could not be replayed",
                    extra={"failed": self.spool_replay.failed, "spool": str(spool.path)},
                )
            self.engine.startup_details = {
                "spool_replayed": self.spool_replay.replayed,
                "spool_failed": self.spool_replay.failed,
            }
        reconcile = (
            self.provider_base is not None and self.provider_base.reconcile_reservations_on_startup
        )
        released = await reconcile_on_startup(self.database.sessions, enabled=reconcile)
        if released is not None and released.abandoned:
            _RESERVATION_LOGGER.warning(
                "Released stale model budget reservations at startup",
                extra={
                    "abandoned": released.abandoned,
                    "tokens": released.input_tokens + released.output_tokens,
                    "cost_usd": str(released.cost_usd),
                },
            )
        await self.engine.start()
        self.started = True

    async def run(self, *, once: bool = False, duration: float | None = None) -> None:
        """Run until stopped by signal or `duration`; `once` performs a single scheduler tick."""
        try:
            await self.start()
            if once:
                await self.engine.schedule_once()
                return
            timer = None
            if duration is not None:
                timer = asyncio.get_running_loop().call_later(duration, self.engine.request_stop)
            try:
                await self.engine.run_forever()
            finally:
                if timer is not None:
                    timer.cancel()
        finally:
            try:
                await self.engine.stop()
            finally:
                if self.models is not None:
                    await self.models.aclose()

    async def close(self) -> None:
        try:
            if self.models is not None:
                await self.models.aclose()
        finally:
            await self.database.close()


def build_runtime(
    settings: AetherSettings,
    agents: Sequence[BaseAgent] | None = None,
    *,
    security_settings: SecuritySettings | None = None,
    provider_settings: ProviderSettings | None = None,
    model_providers: Sequence[ModelProvider] | None = None,
    engine_limits: EngineLimits | None = None,
    resource_monitor: ResourceSnapshotter | None = None,
) -> Runtime:
    """Construct the runtime; nothing touches the database until `Runtime.start`.

    ``model_providers`` replaces the providers built from ``provider_settings`` (used by tests).
    Agent tick intervals, task-control timing and agent limits come from ``settings``.
    ``engine_limits`` replaces the limits derived from the settings (e.g. faster polling in
    end-to-end scenarios). ``resource_monitor`` replaces the host monitor read by the scheduler
    and ORCHESTR's pressure handling (tests pin host resources so load cannot change outcomes).
    """
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    provider_base = provider_settings or ProviderSettings()
    stored = CredentialStore(settings.data_dir).load()
    provider_settings = provider_base.with_credentials(stored)
    web_base = WebSettings()
    web_settings = web_base.model_copy(
        update={"github_token": stored.get("AETHER_WEB_GITHUB_TOKEN", web_base.github_token)}
    )
    register_secrets(
        [
            *stored.values(),
            web_settings.github_token,
            *(
                value
                for name in type(provider_settings).model_fields
                if isinstance(value := getattr(provider_settings, name), SecretStr)
            ),
        ]
    )
    security_settings = security_settings or SecuritySettings()
    database = Database.from_settings(settings)
    recorder = EventRecorder(EventSpool(spool_path(settings)))
    # The only security services of the process; provider hosts join the allowlist before the
    # policy is frozen, and agents receive the services through their contexts.
    security = build_security_services(
        settings,
        database.sessions,
        recorder,
        security_settings=security_settings,
        extra_hosts=allowlist_hosts(provider_settings),
        web_settings=web_settings,
    )
    models = build_model_services(
        provider_settings,
        settings,
        security.permissions,
        ProviderUsageRepository(database.sessions),
        recorder,
        providers=model_providers,
    )
    models.update_hosts = lambda hosts: security.replace_policy(
        build_security_policy(
            settings,
            security_settings=security_settings,
            extra_hosts=hosts,
            web_settings=web_settings,
        )
    )
    limits = engine_limits or EngineLimits.from_settings(settings)
    scheduler_policy = SchedulerPolicy(
        max_concurrent_tasks=settings.max_concurrent_tasks,
        max_concurrent_builds=settings.max_concurrent_builds,
        min_free_disk_bytes=int(settings.min_free_disk_gb * 1024**3),
    )
    scheduler = Scheduler(scheduler_policy, database.sessions)
    monitor = resource_monitor or ResourceMonitor()
    if agents is None:
        agents = build_agents(
            options=runtime_agent_options(
                data_dir=settings.data_dir,
                research_limits=settings.research,
                forge_llm_refine_templates=settings.forge_llm_refine_templates,
            )
        )
    workflows = WorkflowEngine(database.sessions, SkillRegistry(builtin_skills()), recorder)
    engine = Engine(
        database.sessions,
        agents,
        scheduler,
        monitor,
        limits,
        security=security,
        models=models,
        workflows=workflows,
        agent_services=agent_services(
            settings, scheduler_policy, monitor, [a.agent_id for a in agents]
        ),
    )
    return Runtime(
        settings=settings,
        database=database,
        recorder=recorder,
        engine=engine,
        security=security,
        models=models,
        provider_base=provider_base,
        web_settings=web_settings,
        web_base=web_base,
        workflows=workflows,
    )

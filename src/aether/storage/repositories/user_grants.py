"""User web grants: hosts the user allowed SCOUT/ROGUE to read for one objective."""

import ipaddress
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aether.observability.recorder import stage_event
from aether.security.operations import normalize_host
from aether.storage.models import UserWebGrantRecord

MAX_GRANTS_PER_OBJECTIVE = 10
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def grantable_host(raw: str) -> str:
    """A normalized public DNS name, or ``ValueError``: no IPs, localhost or single labels."""
    host = normalize_host(raw)
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise ValueError(f"cannot grant an IP address: {host!r}")
    labels = host.split(".")
    if (
        len(host) > 253
        or len(labels) < 2
        or host.endswith((".localhost", ".local", ".internal"))
        or not all(_LABEL.match(label) for label in labels)
    ):
        raise ValueError(f"cannot grant host {host!r}")
    return host


class UserGrantRepository:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sessions = sessions
        self._clock = clock

    async def grant_hosts(
        self,
        objective_id: UUID,
        hosts: Iterable[str],
        *,
        ttl: timedelta,
        granted_by: str = "USER",
    ) -> list[str]:
        """Record (or refresh) grants; returns the normalized hosts granted."""
        cleaned = sorted({grantable_host(raw) for raw in hosts if raw.strip()})
        if len(cleaned) > MAX_GRANTS_PER_OBJECTIVE:
            raise ValueError(f"at most {MAX_GRANTS_PER_OBJECTIVE} hosts per request")
        now = self._clock()
        async with self._sessions() as session, session.begin():
            for host in cleaned:
                record = await session.scalar(
                    select(UserWebGrantRecord).where(
                        UserWebGrantRecord.objective_id == objective_id,
                        UserWebGrantRecord.host == host,
                    )
                )
                if record is None:
                    record = UserWebGrantRecord(
                        objective_id=objective_id, host=host, granted_by=granted_by
                    )
                    session.add(record)
                record.granted_at = now
                record.expires_at = now + ttl
                record.revoked_at = None
                await session.flush()
                stage_event(
                    session,
                    "security.user_grant_recorded",
                    source="aether.storage",
                    actor=granted_by,
                    aggregate_type="objective",
                    aggregate_id=objective_id,
                    objective_id=objective_id,
                    payload={
                        "host": host,
                        "kind": "web_fetch",
                        "expires_at": record.expires_at,
                        "granted_by": granted_by,
                    },
                )
        return cleaned

    @staticmethod
    async def active_hosts(
        session: AsyncSession, objective_id: UUID, now: datetime
    ) -> frozenset[str]:
        rows = await session.scalars(
            select(UserWebGrantRecord.host).where(
                UserWebGrantRecord.objective_id == objective_id,
                UserWebGrantRecord.revoked_at.is_(None),
                UserWebGrantRecord.expires_at > now,
            )
        )
        return frozenset(rows)

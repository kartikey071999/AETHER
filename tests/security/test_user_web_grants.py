"""User web grants: a URL the user pastes opens read-only research of that host, for that
objective only, until the grant expires."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from web_fixtures import WEB_HOSTS, MockWeb, logical_host, public_resolver

from aether.communication.messages import AgentId
from aether.observability.recorder import EventRecorder
from aether.security import OperationBlocked, PermissionService, SecurityPolicy
from aether.security.operations import Operation, OperationKind
from aether.storage.database import Database
from aether.storage.models import EventRecord, ObjectiveRecord
from aether.storage.repositories.user_grants import UserGrantRepository, grantable_host
from aether.tools import ToolRegistry
from aether.tools.registry import ToolCallContext
from aether.tools.web import SafeWeb, WebSettings, register_web_tools

USER_HOST = "fastapi.example.dev"
PAGE = f"https://{USER_HOST}/tutorial/"
HTML = {"content-type": "text/html; charset=utf-8"}
EventsOf = Callable[[str], Awaitable[list[EventRecord]]]


@pytest.fixture
def policy(policy_factory: Callable[..., SecurityPolicy]) -> SecurityPolicy:
    return policy_factory(max_response_bytes=1024 * 1024, web_allowed_hosts=WEB_HOSTS)


@pytest.fixture
def web() -> MockWeb:
    web = MockWeb()
    page = "<html><head><title>Tutorial</title></head><body><p>Run uvicorn.</p></body></html>"
    web.overrides[(USER_HOST, "/tutorial/")] = httpx.Response(200, text=page, headers=HTML)
    web.overrides[(USER_HOST, "/robots.txt")] = httpx.Response(404, text="none")
    web.overrides[(USER_HOST, "/away")] = httpx.Response(
        302, headers={"location": "https://other.example.dev/x"}
    )
    return web


@pytest.fixture
def tools(
    permissions: PermissionService, database: Database, recorder: EventRecorder, web: MockWeb
) -> ToolRegistry:
    async def no_sleep(_: float) -> None:
        return None

    adapter = SafeWeb(
        permissions,
        database.sessions,
        recorder,
        WebSettings(_env_file=None, allowed_hosts=list(WEB_HOSTS)),
        transport=web.transport,
        resolver=public_resolver,
        monotonic=lambda: 0.0,
        sleep=no_sleep,
    )
    registry = ToolRegistry(permissions)
    register_web_tools(registry, adapter)
    return registry


@pytest.fixture
def grants(database: Database, clock) -> UserGrantRepository:
    return UserGrantRepository(database.sessions, clock=clock)


async def objective(database: Database) -> UUID:
    objective_id = uuid4()
    async with database.sessions() as session, session.begin():
        session.add(ObjectiveRecord(id=objective_id, title="Build from the user's docs"))
    return objective_id


def scoped(objective_id: UUID) -> ToolCallContext:
    return ToolCallContext(objective_id=objective_id)


async def test_granted_host_is_readable_for_its_objective_only(
    tools: ToolRegistry, grants: UserGrantRepository, database: Database, events_of: EventsOf
) -> None:
    mine, other = await objective(database), await objective(database)
    assert await grants.grant_hosts(mine, [f"{USER_HOST.upper()}."], ttl=timedelta(hours=1)) == [
        USER_HOST
    ]

    result = await tools.invoke(AgentId.SCOUT, "web.extract", {"url": PAGE}, scoped(mine))
    assert "Run uvicorn." in result.body.content

    for ctx in (scoped(other), None):
        with pytest.raises(OperationBlocked, match="not allowlisted"):
            await tools.invoke(AgentId.SCOUT, "web.extract", {"url": PAGE}, ctx)
    [recorded] = await events_of("security.user_grant_recorded")
    assert recorded.objective_id == mine and recorded.payload["host"] == USER_HOST


async def test_grant_expires_and_is_web_fetch_only(
    tools: ToolRegistry,
    grants: UserGrantRepository,
    database: Database,
    clock,
    policy: SecurityPolicy,
) -> None:
    mine = await objective(database)
    await grants.grant_hosts(mine, [USER_HOST], ttl=timedelta(minutes=5))
    # A grant never opens the general http_request allowlist.
    http = Operation(
        kind=OperationKind.HTTP_REQUEST,
        target=PAGE,
        hosts=(USER_HOST,),
        requested_by=AgentId.SCOUT,
        objective_id=mine,
    )
    granted = frozenset({USER_HOST})
    assert "not allowlisted" in str(policy.static_violation(http, granted_web_hosts=granted))
    clock.advance(timedelta(minutes=6))
    with pytest.raises(OperationBlocked, match="not allowlisted"):
        await tools.invoke(AgentId.SCOUT, "web.extract", {"url": PAGE}, scoped(mine))


async def test_redirect_to_an_ungranted_host_is_refused(
    tools: ToolRegistry, grants: UserGrantRepository, database: Database, web: MockWeb
) -> None:
    mine = await objective(database)
    await grants.grant_hosts(mine, [USER_HOST], ttl=timedelta(hours=1))
    with pytest.raises(OperationBlocked, match="redirect refused"):
        await tools.invoke(
            AgentId.SCOUT, "web.fetch", {"url": f"https://{USER_HOST}/away"}, scoped(mine)
        )
    assert {logical_host(request) for request in web.requests} == {USER_HOST}


async def test_agents_without_web_permission_gain_nothing_from_a_grant(
    tools: ToolRegistry, grants: UserGrantRepository, database: Database
) -> None:
    mine = await objective(database)
    await grants.grant_hosts(mine, [USER_HOST], ttl=timedelta(hours=1))
    with pytest.raises(OperationBlocked):
        await tools.invoke(AgentId.FORGE, "web.extract", {"url": PAGE}, scoped(mine))


async def test_regranting_refreshes_the_expiry(
    grants: UserGrantRepository, database: Database, clock
) -> None:
    mine = await objective(database)
    await grants.grant_hosts(mine, [USER_HOST], ttl=timedelta(minutes=5))
    clock.advance(timedelta(minutes=4))
    await grants.grant_hosts(mine, [USER_HOST], ttl=timedelta(minutes=5))
    clock.advance(timedelta(minutes=4))
    async with database.sessions() as session:
        assert await UserGrantRepository.active_hosts(session, mine, clock()) == {USER_HOST}


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "[::1]", "localhost", "intranet", "printer.local", "db.internal", "bad_host.com"],
)
def test_only_public_dns_names_can_be_granted(host: str) -> None:
    with pytest.raises(ValueError, match="cannot grant"):
        grantable_host(host)


async def test_grant_count_is_capped(grants: UserGrantRepository, database: Database) -> None:
    mine = await objective(database)
    with pytest.raises(ValueError, match="at most"):
        await grants.grant_hosts(
            mine, [f"h{i}.example.dev" for i in range(11)], ttl=timedelta(hours=1)
        )

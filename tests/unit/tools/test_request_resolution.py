# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Every request that reaches a tool stream ends ``completed`` or ``failed``.

The invariant is **terminal resolution**, not latency: whatever the tool
does -- succeed, fail, raise, be denied by the ACL, or hang forever --
the agent's EventLog ends with exactly one ``tool.<name>.completed`` or
``tool.<name>.failed`` whose ``causation_id`` is the request's event id.

Each path that resolves a request is pinned here:

  - a tool result (``Ok`` / ``Err``) -- the happy and expected-failure
    paths;
  - a tool that raises -- the retry-budget escalation (``.failed`` with
    ``error_class="permanent"``);
  - an ACL denial -- ``.failed`` with ``error_class="permanent"``;
  - a tool that never returns -- the TTL backstop
    (``ToolCallTTLSweeperSystem``, auto-installed by the dispatcher)
    emits ``.failed`` with ``error="ttl_expired"``, exactly once.

Determinism: the tools are gated instead of sleeping, the dispatcher is
driven tick by tick through ``dispatch_once``, and the TTL backstop uses
an injected clock. The only wall-clock left is the deadlock guard in
``_tick_until``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fakeredis.aioredis import FakeRedis

from kntgraph.core.event import CorrelationContext, Event
from kntgraph.core.result import Err, Ok, Result, ToolError
from kntgraph.infra.redis._event_log import RedisEventLogAdapter
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.runner.tool_call_ttl_sweeper import ToolCallTTLSweeperSystem
from kntgraph.security import PrincipalLevel
from kntgraph.stream.event_log import EventLog
from kntgraph.tools import tool_worker
from kntgraph.tools.acl import ToolACL
from kntgraph.tools.manager import WorkerManager
from kntgraph.tools.router import ToolRouter

pytestmark = [pytest.mark.asyncio]

AGENT_ID = "agent-resolution-001"

#: Deadlock guard, not a timing assertion.
_GUARD_TIMEOUT_S = 10.0


# ---------------------------------------------------------------------------
# Tools -- one per resolution path
# ---------------------------------------------------------------------------


@tool_worker(name="resolution_ok_tool", max_concurrency=2, retries=0)
class OkTool:
    """Resolves through the happy path."""

    async def invoke(
        self, *, idempotency_key: str, **kwargs: object
    ) -> Result[dict[str, str], ToolError]:
        return Ok({"status": "ok"})


@tool_worker(name="resolution_err_tool", max_concurrency=2, retries=0)
class ErrTool:
    """Resolves through the expected-failure path."""

    async def invoke(
        self, *, idempotency_key: str, **kwargs: object
    ) -> Result[dict[str, str], ToolError]:
        return Err(ToolError.permanent("tool said no"))


@tool_worker(name="resolution_raising_tool", max_concurrency=2, retries=0)
class RaisingTool:
    """Resolves through the retry-budget escalation."""

    async def invoke(
        self, *, idempotency_key: str, **kwargs: object
    ) -> Result[dict[str, str], ToolError]:
        raise RuntimeError("boom")


@tool_worker(name="resolution_denied_tool", max_concurrency=2, retries=0)
class DeniedTool:
    """Never runs: the ACL refuses the request first."""

    async def invoke(
        self, *, idempotency_key: str, **kwargs: object
    ) -> Result[dict[str, str], ToolError]:
        return Ok({"status": "unreachable"})


@tool_worker(name="resolution_hanging_tool", max_concurrency=2, retries=0)
class HangingTool:
    """Never returns: the gate is never released."""

    gate: asyncio.Event = asyncio.Event()

    async def invoke(
        self, *, idempotency_key: str, **kwargs: object
    ) -> Result[dict[str, str], ToolError]:
        await type(self).gate.wait()
        return Ok({"status": "unreachable"})


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


def _request(tool_name: str, *, principal: str | None = "tenant-a.agent-1") -> Event:
    """A ``tool.<name>.requested`` event in the shape the router expects."""
    return Event.create(
        event_type=f"tool.{tool_name}.requested",
        agent_id=AGENT_ID,
        event_class="domain",
        data={"params": {}},
        correlation=CorrelationContext.new(),
        producer_principal_id=principal,
    )


@asynccontextmanager
async def _pipeline(
    tool_cls: type,
    *,
    acl: ToolACL | None = None,
    sweeper: ToolCallTTLSweeperSystem | None = None,
) -> AsyncIterator[tuple[ReactiveDispatcher, EventLog]]:
    """A dispatcher + worker manager wired for one tool.

    Passing ``sweeper`` replaces the dispatcher's auto-installed TTL
    backstop with the given one (the dispatcher only auto-installs when
    no sweeper is present).
    """
    redis = FakeRedis(decode_responses=False)
    log = EventLog(RedisEventLogAdapter(client=redis))
    dispatcher = ReactiveDispatcher(
        log=log,
        systems=[sweeper] if sweeper is not None else [],
        projections=[],
        redis=redis,
        tool_router=ToolRouter(redis),
    )
    manager = WorkerManager(
        redis=redis,
        event_log=log,
        reaper_interval=5.0,
        reaper_idle_time=10.0,
    )
    manager.register(tool_cls, acl=acl)
    dispatcher.track_agent(AGENT_ID)
    await manager.start()
    try:
        yield dispatcher, log
    finally:
        # Never leave a gated tool in flight: ``stop`` waits for it, so a
        # hanging tool would otherwise hang the teardown.
        gate = getattr(tool_cls, "gate", None)
        if isinstance(gate, asyncio.Event):
            gate.set()
        await manager.stop()


def _resolutions(events: list[Event], request_id: str) -> list[Event]:
    """The events that resolve ``request_id`` (``completed`` / ``failed``)."""
    return [
        event
        for event in events
        if event.event_type.endswith((".completed", ".failed"))
        and str(event.causation_id) == request_id
    ]


async def _tick_until(
    dispatcher: ReactiveDispatcher,
    log: EventLog,
    condition: Callable[[list[Event]], bool],
    *,
    timeout_s: float = _GUARD_TIMEOUT_S,
) -> list[Event]:
    """Tick the dispatcher until ``condition`` holds over the agent's events."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        await dispatcher.dispatch_once()
        events = await log.read(AGENT_ID)
        if condition(events):
            return events
        # Let the worker manager's consume loops make progress.
        await asyncio.sleep(0.005)
    raise AssertionError(
        f"the condition never held within {timeout_s}s "
        f"(guard, not a timing assertion): the request was not resolved."
    )


async def _resolve(
    tool_cls: type,
    tool_name: str,
    *,
    acl: ToolACL | None = None,
    sweeper: ToolCallTTLSweeperSystem | None = None,
) -> tuple[str, list[Event]]:
    """Drive one request to its resolution; returns ``(request_id, events)``."""
    request = _request(tool_name)
    request_id = str(request.event_id)
    async with _pipeline(tool_cls, acl=acl, sweeper=sweeper) as (dispatcher, log):
        await log.append(request)
        events = await _tick_until(
            dispatcher, log, lambda evs: bool(_resolutions(evs, request_id))
        )
        # A few more ticks: a second resolution would be a contract breach.
        for _ in range(3):
            await dispatcher.dispatch_once()
            events = await log.read(AGENT_ID)
    return request_id, events


# ---------------------------------------------------------------------------
# One test per resolution path
# ---------------------------------------------------------------------------


async def test_an_ok_result_resolves_the_request_as_completed() -> None:
    """The happy path: exactly one ``completed`` carries the request id."""
    request_id, events = await _resolve(OkTool, "resolution_ok_tool")

    resolved = _resolutions(events, request_id)
    assert [event.event_type for event in resolved] == [
        "tool.resolution_ok_tool.completed"
    ]


async def test_an_err_result_resolves_the_request_as_failed() -> None:
    """An expected failure is a resolution too, not a silent drop."""
    request_id, events = await _resolve(ErrTool, "resolution_err_tool")

    resolved = _resolutions(events, request_id)
    assert [event.event_type for event in resolved] == [
        "tool.resolution_err_tool.failed"
    ]
    assert resolved[0].data["error"] == "tool said no"


async def test_a_tool_that_raises_resolves_the_request_as_failed() -> None:
    """A hard crash is escalated to a permanent failure, not left pending."""
    request_id, events = await _resolve(RaisingTool, "resolution_raising_tool")

    resolved = _resolutions(events, request_id)
    assert [event.event_type for event in resolved] == [
        "tool.resolution_raising_tool.failed"
    ]
    assert resolved[0].data["error_class"] == "permanent"
    assert "Retry budget exhausted" in str(resolved[0].data["error"])


async def test_an_acl_denial_resolves_the_request_as_failed() -> None:
    """A request the ACL refuses is resolved without the tool ever running."""
    request_id, events = await _resolve(
        DeniedTool,
        "resolution_denied_tool",
        acl=ToolACL(required_level=PrincipalLevel.admin),
    )

    resolved = _resolutions(events, request_id)
    assert [event.event_type for event in resolved] == [
        "tool.resolution_denied_tool.failed"
    ]
    assert resolved[0].data["error_class"] == "permanent"
    assert "role_insufficient" in str(resolved[0].data["error"])


async def test_a_request_without_a_principal_is_resolved_as_failed() -> None:
    """No principal on the request is a denial, not a hang."""
    request = _request("resolution_denied_tool", principal=None)
    request_id = str(request.event_id)

    async with _pipeline(
        DeniedTool, acl=ToolACL(required_level=PrincipalLevel.admin)
    ) as (dispatcher, log):
        await log.append(request)
        events = await _tick_until(
            dispatcher, log, lambda evs: bool(_resolutions(evs, request_id))
        )

    resolved = _resolutions(events, request_id)
    assert [event.event_type for event in resolved] == [
        "tool.resolution_denied_tool.failed"
    ]
    assert resolved[0].data["error"] == "acl_denied_no_principal"


async def test_a_hanging_tool_is_resolved_by_the_ttl_backstop_exactly_once() -> None:
    """A tool that never returns still resolves -- once, through the sweeper."""
    HangingTool.gate = asyncio.Event()  # never released
    sweeper = ToolCallTTLSweeperSystem(now=datetime.now(UTC) + timedelta(hours=1))

    request_id, events = await _resolve(
        HangingTool,
        "resolution_hanging_tool",
        sweeper=sweeper,
    )

    resolved = _resolutions(events, request_id)
    assert [event.event_type for event in resolved] == [
        "tool.resolution_hanging_tool.failed"
    ]
    assert resolved[0].data["error"] == "ttl_expired"

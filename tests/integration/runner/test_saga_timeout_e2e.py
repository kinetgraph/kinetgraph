# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""End-to-end: the saga deadline fires while its tool is still in flight (ADR-096).

The unit tests pin the timeout system's arithmetic and the cadence
derivation; this one pins the wiring against a real Redis. The declared
trigger starts the saga, the saga dispatches its step's tool, the tool
stays in flight, and the deadline the dispatcher derived from the saga's
own timeout emits ``saga.<name>.timed_out`` -- with the request still
pending.

``SlowTool`` is what makes it deterministic: the request never resolves
on its own, so the timeout can only come from the deadline, never from a
completion that happened to arrive late. The waits are guards, not
timing assertions.
"""

from __future__ import annotations

import asyncio

import pytest

from kntgraph.concordos.saga import SagaConfig, SagaStepConfig, WorkflowSagaConcordo
from kntgraph.core.event import CorrelationContext, Event
from kntgraph.core.world.components import ToolCallTTL
from kntgraph.infra.redis import RedisEventLogAdapter
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.stream.event_log import EventLog
from kntgraph.testing.tools import make_slow_tool
from kntgraph.tools import ToolRouter, WorkerManager
from kntgraph.tools.executors import AsyncInProcFactory

pytestmark = [pytest.mark.asyncio]

# How long the test waits for a state the framework is expected to reach.
# A guard against a hang; the deadline under test is one second.
_GUARD_S = 15.0

# The saga's own budget, in milliseconds. ``SagaTimeoutSystem`` derives a
# 250 ms cadence from it, so the deadline is observed within a sweep or two.
_SAGA_TIMEOUT_MS = 1_000


async def _until(condition, *, timeout_s: float = _GUARD_S) -> None:
    """Poll ``condition`` until it holds; the timeout is a guard."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        if await condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"the condition never held within {timeout_s}s (guard)")


async def test_the_saga_deadline_fires_while_the_tool_is_still_in_flight(
    clean_redis,
) -> None:
    """A saga whose step never resolves times out on its own deadline."""
    tool = make_slow_tool(name="slow_charge", duration_s=30.0)
    config = SagaConfig(
        name="slow_flow",
        steps=(SagaStepConfig(name="charge", tool_name=tool.name, timeout_ms=30_000),),
        saga_timeout_ms=_SAGA_TIMEOUT_MS,
        trigger_event="order.created",
    )
    concordo = WorkflowSagaConcordo(config)

    log = EventLog(RedisEventLogAdapter(client=clean_redis))
    manager = WorkerManager(
        redis=clean_redis,
        event_log=log,
        # The reaper stays out of the picture: the request under test is
        # legitimately in flight, and a reclaim would resolve it for the
        # wrong reason.
        reaper_interval=60.0,
        reaper_idle_time=60.0,
    )
    manager.register(tool, acl=None, executor_factory=AsyncInProcFactory())

    dispatcher = ReactiveDispatcher(
        log=log,
        systems=list(concordo.systems),
        projections=list(concordo.projections),
        redis=clean_redis,
        tool_router=ToolRouter(clean_redis),
        tool_ttls=ToolCallTTL(default_ttl_seconds=30.0),
        poll_interval=0.05,
        rediscovery_interval_seconds=0.2,
        fallback_poll_interval=0.2,
        heartbeat_interval_seconds=0.0,
    )
    dispatcher.track_agent("a-1")

    agent_id = "a-1"

    async def _saw(event_type: str) -> bool:
        """True when ``agent_id``'s log already carries ``event_type``."""
        events = await log.read(agent_id)
        return any(event.event_type == event_type for event in events)

    async def _tool_in_flight() -> bool:
        return tool.started.is_set()

    await manager.start()
    await dispatcher.start()
    try:
        await log.append(
            Event.create(
                event_type="order.created",
                agent_id=agent_id,
                event_class="domain",
                data={"order_id": "ord-1"},
                correlation=CorrelationContext.new(),
            )
        )

        # The trigger started the saga and the saga dispatched its step.
        await _until(_tool_in_flight)
        assert await _saw(f"tool.{tool.name}.requested")

        # The deadline fires with the request still pending.
        await _until(lambda: _saw(f"saga.{config.name}.timed_out"))

        assert not tool.finished.is_set()
        assert not await _saw(f"tool.{tool.name}.completed")
        assert tool.invocations == 1
    finally:
        tool.release()
        await dispatcher.stop()
        await manager.stop()

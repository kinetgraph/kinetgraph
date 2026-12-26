# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
Integration test: an agent does not block on a slow tool.

Scenario: two tool requests arrive for the SAME agent. The slow tool is
still in flight when the fast tool completes; the fast completion must
reach the EventLog and be folded into the agent's component **while the
slow tool is still running**.

The invariant is **interleaving**, not elapsed time. An earlier version
of this test asserted wall-clock budgets (``< 0.5s`` for the fast tool,
``>= 2.8s`` for the slow one, ``> 2.0s`` between them) against tools that
slept for 3.0s and 0.05s: under load the polling budget ran out and the
test reported a blocking agent that never existed. Here the tools are
**gated** -- each returns only when the test releases it -- and the
dispatcher is driven **tick by tick** (``dispatch_once``), so the only
wall-clock left is the deadlock guard in ``_tick_until_event``.

If the framework ever awaited the slow tool before consuming the fast
one, the fast completion would never appear while the slow gate is
closed and the guard would fail the test.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

import pytest
from fakeredis.aioredis import FakeRedis

from kntgraph.core.event import Event, correlation_middleware
from kntgraph.core.result import Ok, Result, ToolError
from kntgraph.core.world import DomainComponent, World, domain_component
from kntgraph.infra.redis._event_log import RedisEventLogAdapter
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.stream.event_log import EventLog
from kntgraph.tools import tool_worker
from kntgraph.tools.manager import WorkerManager
from kntgraph.tools.router import ToolRouter

pytestmark = [pytest.mark.asyncio]

AGENT_ID = "agent-non-blocking-001"
SLOW_REQUESTED = "tool.gated_slow_tool.requested"
SLOW_COMPLETED = "tool.gated_slow_tool.completed"
FAST_REQUESTED = "tool.gated_fast_tool.requested"
FAST_COMPLETED = "tool.gated_fast_tool.completed"

#: Deadlock guard for "the completion never arrives". Generous on
#: purpose: it is not an assertion about speed.
_GUARD_TIMEOUT_S = 10.0


# ---------------------------------------------------------------------------
# Domain component & projection
# ---------------------------------------------------------------------------


@domain_component("request.submitted")
@dataclass(frozen=True, slots=True)
class InterleavedAgentComponent(DomainComponent):
    """Which of the two tool completions the fold has already seen."""

    fast_completed: bool = False
    slow_completed: bool = False


class InterleavedAgentProjection:
    """Folds tool completions into :class:`InterleavedAgentComponent`."""

    def __call__(self, world: World, events: list[Event]) -> World:
        new_views = dict(world.views)
        changed = False

        for event in events:
            view = new_views.get(event.agent_id)
            if view is None:
                continue
            comp = view.get_component(InterleavedAgentComponent)
            if comp is None:
                continue

            if event.event_type == FAST_COMPLETED and not comp.fast_completed:
                new_comp = replace(comp, fast_completed=True)
            elif event.event_type == SLOW_COMPLETED and not comp.slow_completed:
                new_comp = replace(comp, slow_completed=True)
            else:
                continue

            new_components = dict(view.components)
            new_components[InterleavedAgentComponent] = new_comp
            new_views[event.agent_id] = replace(view, components=new_components)
            changed = True

        if not changed:
            return world

        new_storage = world.storage
        for agent_id, view in new_views.items():
            if world.views.get(agent_id) is not view:
                new_storage = new_storage.clone_with_entity(
                    agent_id, dict(view.components)
                )

        return World(tick=world.tick, storage=new_storage, views=new_views)


class RecordingSystem:
    """Records the agent's component on every tick (the observable state)."""

    def __init__(self) -> None:
        self.seen: list[InterleavedAgentComponent | None] = []

    def __call__(self, world: World) -> list[Event]:
        view = world.views.get(AGENT_ID)
        self.seen.append(
            view.get_component(InterleavedAgentComponent) if view is not None else None
        )
        return []

    @property
    def latest(self) -> InterleavedAgentComponent | None:
        """The component as of the last tick, or ``None`` before the first."""
        return self.seen[-1] if self.seen else None


# ---------------------------------------------------------------------------
# Gated tool workers
# ---------------------------------------------------------------------------


@tool_worker(name="gated_slow_tool", max_concurrency=10, retries=0)
class GatedSlowTool:
    """A tool that returns only when the test releases its gate."""

    gate: asyncio.Event = asyncio.Event()

    async def invoke(
        self,
        *,
        idempotency_key: str,
        state: str = "",
        **kwargs: object,
    ) -> Result[dict[str, str], ToolError]:
        await type(self).gate.wait()
        return Ok({"status": "slow_done"})


@tool_worker(name="gated_fast_tool", max_concurrency=10, retries=0)
class GatedFastTool:
    """A tool that returns only when the test releases its gate."""

    gate: asyncio.Event = asyncio.Event()

    async def invoke(
        self,
        *,
        idempotency_key: str,
        state: str = "",
        **kwargs: object,
    ) -> Result[dict[str, str], ToolError]:
        await type(self).gate.wait()
        return Ok({"status": "fast_done"})


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _tick_until_folded(
    dispatcher: ReactiveDispatcher,
    log: EventLog,
    recorder: RecordingSystem,
    event_type: str,
    is_folded: Callable[[InterleavedAgentComponent], bool],
    *,
    timeout_s: float = _GUARD_TIMEOUT_S,
) -> list[Event]:
    """Tick until ``event_type`` is in the log **and** folded into the agent.

    The log and the World are one tick apart: a completion appended while
    a tick is running is read by the *next* tick. Waiting for the fold --
    not for the append -- is what makes the assertion below meaningful.

    The timeout is a deadlock guard, not a timing assertion: a blocked
    agent exhausts it and the test fails naming the event that never
    arrived.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        await dispatcher.dispatch_once()
        events = await log.read(AGENT_ID)
        folded = recorder.latest
        if (
            any(event.event_type == event_type for event in events)
            and folded is not None
            and is_folded(folded)
        ):
            return events
        # Let the worker manager's consume loops make progress.
        await asyncio.sleep(0.005)
    raise AssertionError(
        f"{event_type} never reached the agent's World within {timeout_s}s "
        f"(guard, not a timing assertion): the agent blocked."
    )


def _types(events: list[Event]) -> list[str]:
    """The event types, in log order."""
    return [event.event_type for event in events]


# ---------------------------------------------------------------------------
# Test case
# ---------------------------------------------------------------------------


async def test_the_agent_folds_a_fast_completion_while_a_slow_tool_runs() -> None:
    """A slow tool in flight must not stop the agent from folding a fast one."""
    redis_client = FakeRedis(decode_responses=False)
    event_log = EventLog(RedisEventLogAdapter(client=redis_client))
    tool_router = ToolRouter(redis_client)
    recorder = RecordingSystem()

    dispatcher = ReactiveDispatcher(
        log=event_log,
        systems=[recorder],
        projections=[InterleavedAgentProjection()],
        redis=redis_client,
        tool_router=tool_router,
    )

    worker_manager = WorkerManager(
        redis=redis_client,
        event_log=event_log,
        reaper_interval=5.0,
        reaper_idle_time=10.0,
    )
    worker_manager.register(GatedSlowTool, acl=None)
    worker_manager.register(GatedFastTool, acl=None)

    GatedSlowTool.gate = asyncio.Event()
    GatedFastTool.gate = asyncio.Event()

    # Seed the agent and dispatch BOTH tool requests to the SAME agent.
    correlation_middleware.start(metadata={"test": "non_blocking"})
    corr = correlation_middleware.current()
    principal = "tenant-a.agent-1"

    await event_log.append(
        Event.create(
            event_type="agent.spawned",
            agent_id=AGENT_ID,
            event_class="lifecycle",
            correlation=corr,
            data={"role": "test_agent"},
            producer_principal_id=principal,
        )
    )
    await event_log.append(
        Event.create(
            event_type="request.submitted",
            agent_id=AGENT_ID,
            event_class="domain",
            correlation=corr,
            data={"fast_completed": False, "slow_completed": False},
            producer_principal_id=principal,
        )
    )
    await event_log.append(
        Event.create(
            event_type=SLOW_REQUESTED,
            agent_id=AGENT_ID,
            event_class="domain",
            correlation=corr,
            data={"params": {"job": "slow_task"}},
            producer_principal_id=principal,
        )
    )
    await event_log.append(
        Event.create(
            event_type=FAST_REQUESTED,
            agent_id=AGENT_ID,
            event_class="domain",
            correlation=corr,
            data={"params": {"job": "fast_task"}},
            producer_principal_id=principal,
        )
    )

    dispatcher.track_agent(AGENT_ID)
    correlation_middleware.clear()

    await worker_manager.start()
    try:
        # The fast tool finishes while the slow one is still gated.
        GatedFastTool.gate.set()

        events = await _tick_until_folded(
            dispatcher,
            event_log,
            recorder,
            FAST_COMPLETED,
            lambda comp: comp.fast_completed,
        )

        assert SLOW_COMPLETED not in _types(events), (
            "The slow tool completed before its gate was released."
        )
        folded = recorder.latest
        assert folded is not None, "The agent has no component after the fold."
        assert folded.slow_completed is False, (
            "The slow completion was folded while its tool was still in flight."
        )

        # Only now does the slow tool finish.
        GatedSlowTool.gate.set()

        events = await _tick_until_folded(
            dispatcher,
            event_log,
            recorder,
            SLOW_COMPLETED,
            lambda comp: comp.slow_completed,
        )

        types = _types(events)
        assert types.index(FAST_COMPLETED) < types.index(SLOW_COMPLETED), (
            "The slow completion reached the log before the fast one."
        )
        folded = recorder.latest
        assert folded is not None
        assert folded.fast_completed is True
    finally:
        # Never leave a gated tool in flight: ``stop`` waits for it, so a
        # failed assertion above would otherwise hang the teardown.
        GatedFastTool.gate.set()
        GatedSlowTool.gate.set()
        await worker_manager.stop()

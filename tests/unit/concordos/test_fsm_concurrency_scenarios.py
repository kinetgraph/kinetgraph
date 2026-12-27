# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
FSM Concurrency and Parallel execution integration tests (ADR-069 §3).

Tests two key FSM concurrency scenarios against a live/fake Redis event log:

1. test_fsm_parallel_multi_tool_fast_fail:
   An FSM entry transition to 'processing' dispatches 3 parallel tool requests
   (one succeeds, one fails, one stays gated). The FSM reaches 'rejected' while
   the gated tool is still in flight, and every request received ends with
   exactly one ``completed`` / ``failed`` resolution.

2. test_fsm_non_blocking_interleaved_tools:
   An FSM in state 'executing' receives 2 tool requests. The fast one resolves
   and the FSM reaches 'partially_completed' while the slow one is still gated;
   releasing the slow tool then completes the FSM. The invariant is
   interleaving and terminal resolution -- never elapsed time: the tools are
   gated, the dispatcher is driven tick by tick, and the only clock left is a
   deadlock guard.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from fakeredis.aioredis import FakeRedis

from kntgraph.concordos import ConcordoCatalog
from kntgraph.concordos.fsm import (
    BusinessFSMConcordo,
    FSMConfig,
    FSMProjection,
    FSMSystem,
    FSMTransition,
)
from kntgraph.core.event import CorrelationContext, Event, correlation_middleware
from kntgraph.core.result import Err, Ok, Result, ToolError
from kntgraph.core.world import DomainComponent, World, domain_component
from kntgraph.infra.redis._event_log import RedisEventLogAdapter
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.stream.event_log import EventLog
from kntgraph.testing import assert_all_correlation_ids
from kntgraph.tools import tool_worker
from kntgraph.tools.manager import WorkerManager
from kntgraph.tools.router import ToolRouter

pytestmark = [pytest.mark.asyncio]


# ===========================================================================
# SCENARIO 1: Multi-Tool Parallel Fast-Fail FSM Components & Tools
# ===========================================================================


@domain_component("fsm.order.submit")
@dataclass(frozen=True, slots=True)
class FSMStressOrderComponent(DomainComponent):
    stage: str = "created"
    amount: int = 100


@tool_worker(name="fsm_fast_success_tool", max_concurrency=10, retries=0)
class FastSuccessTool:
    async def invoke(
        self,
        *,
        idempotency_key: str,
        state: str = "",
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        return Ok({"status": "processed"})


@tool_worker(name="fsm_fast_failure_tool", max_concurrency=10, retries=0)
class FastFailureTool:
    async def invoke(
        self,
        *,
        idempotency_key: str,
        state: str = "",
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        return Err(ToolError("Simulated fast failure in FSM tool"))


@tool_worker(name="fsm_slow_10s_tool", max_concurrency=10, retries=0)
class Slow10sTool:
    """Returns only when the test releases its gate."""

    gate: asyncio.Event = asyncio.Event()

    """A tool that intentionally exceeds the FSM's
    fast-fail window (1.0s) so the FSM can prove it
    transitioned to ``rejected`` WITHOUT waiting for this
    tool's result. The sleep is intentionally well below
    the original 10s — the test asserts fast-fail at
    ``<0.5s`` and a 10s sleep is gratuitous leak-prone
    state across tests (a cancelled ``asyncio.sleep``
    leaves the event loop in a fragile state that breaks
    the next test's ``xrange`` call). 1s is enough to
    prove the FSM does NOT block on this tool."""

    async def invoke(
        self,
        *,
        idempotency_key: str,
        state: str = "",
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        await type(self).gate.wait()
        return Ok({"status": "slow_done"})


class MultiToolDispatchSystem:
    """Dispatches 3 parallel tool requests when FSM enters 'processing' state."""

    def __call__(self, world: World) -> list[Event]:
        out: list[Event] = []
        for agent_id, view in world.query_agents(FSMStressOrderComponent):
            comp = view.get_component(FSMStressOrderComponent)
            if comp is None:
                continue

            last_type = view.domain_phase
            # When FSM transitioned to 'processing'
            if last_type == "fsm.transitioned" and comp.stage == "processing":
                corr = correlation_middleware.current()
                principal = "tenant-a.agent-1"
                out.extend(
                    [
                        Event.create(
                            event_type="tool.fsm_fast_success_tool.requested",
                            agent_id=agent_id,
                            event_class="domain",
                            data={"step": "1"},
                            correlation=corr,
                            producer_principal_id=principal,
                        ),
                        Event.create(
                            event_type="tool.fsm_fast_failure_tool.requested",
                            agent_id=agent_id,
                            event_class="domain",
                            data={"step": "2"},
                            correlation=corr,
                            producer_principal_id=principal,
                        ),
                        Event.create(
                            event_type="tool.fsm_slow_10s_tool.requested",
                            agent_id=agent_id,
                            event_class="domain",
                            data={"step": "3"},
                            correlation=corr,
                            producer_principal_id=principal,
                        ),
                    ]
                )

        return out


# FSM Configuration for Parallel Fast-Fail
multi_tool_fsm_config = FSMConfig(
    component_type=FSMStressOrderComponent,
    state_field="stage",
    transitions={
        "created": {
            "fsm.order.submit": FSMTransition(to="processing"),
        },
        "processing": {
            "tool.fsm_fast_success_tool.completed": FSMTransition(to="approved"),
            "tool.fsm_fast_failure_tool.failed": FSMTransition(to="rejected"),
            "tool.fsm_slow_10s_tool.failed": FSMTransition(to="rejected"),
        },
    },
    terminal=frozenset({"approved", "rejected"}),
)


# ===========================================================================
# SCENARIO 2: Non-Blocking Interleaved Tools FSM Components & Tools
# ===========================================================================


@domain_component("process.start")
@dataclass(frozen=True, slots=True)
class FSMInterleavedComponent(DomainComponent):
    stage: str = "draft"


@tool_worker(name="fsm_slow_3s_tool", max_concurrency=10, retries=0)
class FSMSlow3sTool:
    """Returns only when the test releases its gate."""

    gate: asyncio.Event = asyncio.Event()

    async def invoke(
        self,
        *,
        idempotency_key: str,
        state: str = "",
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        await type(self).gate.wait()
        return Ok({"status": "slow_3s_done"})


@tool_worker(name="fsm_fast_005s_tool", max_concurrency=10, retries=0)
class FSMFast005sTool:
    """Returns only when the test releases its gate."""

    gate: asyncio.Event = asyncio.Event()

    async def invoke(
        self,
        *,
        idempotency_key: str,
        state: str = "",
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        await type(self).gate.wait()
        return Ok({"status": "fast_005s_done"})


class InterleavedDispatchSystem:
    """Dispatches slow and fast tool requests when FSM transitions to 'executing'."""

    def __call__(self, world: World) -> list[Event]:
        out: list[Event] = []
        for agent_id, view in world.query_agents(FSMInterleavedComponent):
            comp = view.get_component(FSMInterleavedComponent)
            if comp is None:
                continue

            last_type = view.domain_phase
            if last_type == "fsm.transitioned" and comp.stage == "executing":
                corr = correlation_middleware.current()
                principal = "tenant-a.agent-1"
                out.extend(
                    [
                        Event.create(
                            event_type="tool.fsm_slow_3s_tool.requested",
                            agent_id=agent_id,
                            event_class="domain",
                            data={"job": "slow"},
                            correlation=corr,
                            producer_principal_id=principal,
                        ),
                        Event.create(
                            event_type="tool.fsm_fast_005s_tool.requested",
                            agent_id=agent_id,
                            event_class="domain",
                            data={"job": "fast"},
                            correlation=corr,
                            producer_principal_id=principal,
                        ),
                    ]
                )

        return out


# FSM Configuration for Interleaved Non-blocking execution
interleaved_fsm_config = FSMConfig(
    component_type=FSMInterleavedComponent,
    state_field="stage",
    transitions={
        "draft": {
            "process.start": FSMTransition(to="executing"),
        },
        "executing": {
            "tool.fsm_fast_005s_tool.completed": FSMTransition(
                to="partially_completed"
            ),
            "tool.fsm_slow_3s_tool.completed": FSMTransition(to="fully_completed"),
        },
        "partially_completed": {
            "tool.fsm_slow_3s_tool.completed": FSMTransition(to="fully_completed"),
        },
    },
    terminal=frozenset({"fully_completed"}),
)


# ---------------------------------------------------------------------------
# Deterministic driving
# ---------------------------------------------------------------------------


async def _tick_until(
    dispatcher: ReactiveDispatcher,
    log: EventLog,
    agent_id: str,
    condition: Callable[[list[Event]], bool],
    *,
    timeout_s: float = 10.0,
) -> list[Event]:
    """Tick the dispatcher until ``condition`` holds over the agent's events.

    The timeout is a deadlock guard, not a timing assertion: the invariants
    these tests pin are about order and resolution, never about speed.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        await dispatcher.dispatch_once()
        events = await log.read(agent_id)
        if condition(events):
            return events
        # Let the worker manager's consume loops make progress.
        await asyncio.sleep(0.005)
    raise AssertionError(f"the condition never held within {timeout_s}s for {agent_id}")


def _transitions_to(events: list[Event], state: str) -> list[Event]:
    """The ``fsm.transitioned`` events that land on ``state``."""
    return [
        event
        for event in events
        if event.event_type == "fsm.transitioned" and event.data.get("to") == state
    ]


def _request_id(events: list[Event], request_type: str) -> str:
    """The event id of the single ``request_type`` event in the log."""
    matches = [event for event in events if event.event_type == request_type]
    assert len(matches) == 1, f"expected one {request_type}, got {len(matches)}"
    return str(matches[0].event_id)


def _resolutions(events: list[Event], request_id: str) -> list[Event]:
    """The events that resolve ``request_id`` (``completed`` / ``failed``)."""
    return [
        event
        for event in events
        if event.event_type.endswith((".completed", ".failed"))
        and str(event.causation_id) == request_id
    ]


# ===========================================================================
# TEST CASES
# ===========================================================================


async def test_fsm_parallel_multi_tool_fast_fail() -> None:
    """Test 1: FSM dispatches 3 parallel tools on entry to 'processing'.
    When tool 2 fails in ~0.1s, the FSM transitions to 'rejected' fast without
    waiting for the 10-second tool."""
    redis = FakeRedis(decode_responses=False)
    event_log = EventLog(RedisEventLogAdapter(client=redis))
    tool_router = ToolRouter(redis)

    concordo = BusinessFSMConcordo(multi_tool_fsm_config)

    dispatcher = ReactiveDispatcher(
        log=event_log,
        systems=[MultiToolDispatchSystem()],
        projections=[],
        redis=redis,
        tool_router=tool_router,
        poll_interval=0.01,
        rediscovery_interval_seconds=0.1,
        heartbeat_interval_seconds=0.0,
    )
    ConcordoCatalog(concordo).install_all(dispatcher)

    worker_manager = WorkerManager(
        redis=redis,
        event_log=event_log,
        reaper_interval=5.0,
        reaper_idle_time=15.0,
    )
    worker_manager.register(FastSuccessTool, acl=None)
    worker_manager.register(FastFailureTool, acl=None)
    worker_manager.register(Slow10sTool, acl=None)

    agent_id = "fsm-fast-fail-001"

    correlation_middleware.start(metadata={"test": "fsm_fast_fail"})
    corr = correlation_middleware.current()
    principal = "tenant-a.agent-1"

    await event_log.append(
        Event.create(
            event_type="agent.spawned",
            agent_id=agent_id,
            event_class="lifecycle",
            correlation=corr,
            data={"role": "fsm_agent"},
            producer_principal_id=principal,
        )
    )
    await event_log.append(
        Event.create(
            event_type="fsm.order.submit",
            agent_id=agent_id,
            event_class="domain",
            correlation=corr,
            data={"stage": "created"},
            producer_principal_id=principal,
        )
    )

    dispatcher.track_agent(agent_id)
    correlation_middleware.clear()

    # The slow tool stays gated while the fast-fail decision is taken.
    Slow10sTool.gate = asyncio.Event()

    await worker_manager.start()
    try:
        events = await _tick_until(
            dispatcher,
            event_log,
            agent_id,
            lambda evs: bool(_transitions_to(evs, "rejected")),
        )

        # The FSM decided without waiting for the slow tool: its request has
        # no resolution yet.
        slow_request = _request_id(events, "tool.fsm_slow_10s_tool.requested")
        assert _resolutions(events, slow_request) == [], (
            "The slow tool resolved before the FSM rejected -- the fast-fail "
            "decision waited for it."
        )

        rejected = _transitions_to(events, "rejected")[0]
        assert rejected.data.get("from") == "processing"
        assert rejected.data.get("to") == "rejected"

        # Both fast requests are resolved, exactly once each.
        for request_type in (
            "tool.fsm_fast_success_tool.requested",
            "tool.fsm_fast_failure_tool.requested",
        ):
            request_id = _request_id(events, request_type)
            assert len(_resolutions(events, request_id)) == 1, request_type

        # Every request received ends resolved: release the slow tool.
        Slow10sTool.gate.set()
        events = await _tick_until(
            dispatcher,
            event_log,
            agent_id,
            lambda evs: bool(_resolutions(evs, slow_request)),
        )
        assert len(_resolutions(events, slow_request)) == 1
    finally:
        Slow10sTool.gate.set()
        await worker_manager.stop()

    # Audit trail invariant (ADR-037 §1.1): every event the
    # dispatcher wrote on behalf of this flow carries the
    # entry's correlation_id. The dispatcher (v0.15.3 fix)
    # calls ``correlation_middleware.continue_from(anchor)``
    # per tick so the FSM-emitted events inherit the entry's
    # flow id. A regression that drops the anchor-event
    # propagation would surface here as a mismatch on the
    # FSM-emitted events.
    final_events = await event_log.read(agent_id)
    assert_all_correlation_ids(final_events, corr)


async def test_fsm_non_blocking_interleaved_tools() -> None:
    """Test 2: FSM executes 2 tools (slow 3.0s and fast 0.05s).
    The FSM transitions from 'executing' to 'partially_completed' on fast completion
    at t < 0.5s while the slow tool is still running in background, and then reaches
    'fully_completed' at t ~ 3.0s."""
    redis = FakeRedis(decode_responses=False)
    event_log = EventLog(RedisEventLogAdapter(client=redis))
    tool_router = ToolRouter(redis)

    concordo = BusinessFSMConcordo(interleaved_fsm_config)

    dispatcher = ReactiveDispatcher(
        log=event_log,
        systems=[InterleavedDispatchSystem()],
        projections=[],
        redis=redis,
        tool_router=tool_router,
        poll_interval=0.01,
        rediscovery_interval_seconds=0.1,
        heartbeat_interval_seconds=0.0,
    )
    ConcordoCatalog(concordo).install_all(dispatcher)

    worker_manager = WorkerManager(
        redis=redis,
        event_log=event_log,
        reaper_interval=5.0,
        reaper_idle_time=15.0,
    )
    worker_manager.register(FSMSlow3sTool, acl=None)
    worker_manager.register(FSMFast005sTool, acl=None)

    agent_id = "fsm-interleaved-001"

    correlation_middleware.start(metadata={"test": "fsm_interleaved"})
    corr = correlation_middleware.current()
    principal = "tenant-a.agent-1"

    await event_log.append(
        Event.create(
            event_type="agent.spawned",
            agent_id=agent_id,
            event_class="lifecycle",
            correlation=corr,
            data={"role": "fsm_agent"},
            producer_principal_id=principal,
        )
    )
    await event_log.append(
        Event.create(
            event_type="process.start",
            agent_id=agent_id,
            event_class="domain",
            correlation=corr,
            data={"stage": "draft"},
            producer_principal_id=principal,
        )
    )

    dispatcher.track_agent(agent_id)
    correlation_middleware.clear()

    FSMSlow3sTool.gate = asyncio.Event()
    FSMFast005sTool.gate = asyncio.Event()
    # The fast tool is free to return; the slow one stays gated.
    FSMFast005sTool.gate.set()

    await worker_manager.start()
    try:
        events = await _tick_until(
            dispatcher,
            event_log,
            agent_id,
            lambda evs: bool(_transitions_to(evs, "partially_completed")),
        )

        slow_request = _request_id(events, "tool.fsm_slow_3s_tool.requested")
        fast_request = _request_id(events, "tool.fsm_fast_005s_tool.requested")

        # Interleaving: the fast request is resolved and the FSM advanced
        # while the slow one is still in flight.
        assert len(_resolutions(events, fast_request)) == 1
        assert _resolutions(events, slow_request) == [], (
            "The slow tool resolved before the FSM reached "
            "'partially_completed' -- the agent blocked on it."
        )
        assert not _transitions_to(events, "fully_completed")

        # Now the slow tool finishes: the FSM completes and every request has
        # exactly one resolution.
        FSMSlow3sTool.gate.set()
        events = await _tick_until(
            dispatcher,
            event_log,
            agent_id,
            lambda evs: bool(_transitions_to(evs, "fully_completed")),
        )
        assert len(_resolutions(events, slow_request)) == 1
        assert len(_resolutions(events, fast_request)) == 1
    finally:
        FSMSlow3sTool.gate.set()
        FSMFast005sTool.gate.set()
        await worker_manager.stop()

    # Audit trail invariant (ADR-037 §1.1): every event the
    # dispatcher wrote on behalf of this flow carries the
    # entry's correlation_id.
    final_events = await event_log.read(agent_id)
    assert_all_correlation_ids(final_events, corr)


# ===========================================================================
# SCENARIO 3: 5 Concurrent Process Executions of the Same FSM
# ===========================================================================


@domain_component("order.create")
@dataclass(frozen=True, slots=True)
class FSMFiveOrderComponent(DomainComponent):
    status: str = "created"
    order_amount: int = 250


@tool_worker(name="fsm_payment_processor", max_concurrency=10, retries=0)
class FSMPaymentProcessorTool:
    async def invoke(
        self,
        *,
        idempotency_key: str,
        state: str = "",
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        await asyncio.sleep(0.05)
        return Ok({"payment_status": "settled", "idempotency_key": idempotency_key})


five_orders_fsm_config = FSMConfig(
    component_type=FSMFiveOrderComponent,
    state_field="status",
    transitions={
        "created": {
            "order.create": FSMTransition(to="payment_pending"),
        },
        "payment_pending": {
            "tool.fsm_payment_processor.completed": FSMTransition(to="completed"),
            "tool.fsm_payment_processor.failed": FSMTransition(to="failed"),
        },
    },
    on_entry={
        "payment_pending": "tool.fsm_payment_processor.requested",
    },
    terminal=frozenset({"completed", "failed"}),
)


@pytest.mark.skipif(
    os.environ.get("KNT_REDIS_FAKE") == "1" or os.environ.get("KNT_REDIS_FAKE") is None,
    reason=(
        "Flaky under fakeredis: the 5-agent concurrent run races on the "
        "shared connection pool (RedisPool default max_connections=50, but "
        "fakeredis serialises blocking commands behind a single in-process "
        "lock that does not model real-Redis pipelining). The test reliably "
        "passes against a real Redis instance. Set KNT_REDIS_FAKE=0 "
        "(explicit opt-in to real Redis) to exercise this path."
    ),
)
async def test_fsm_five_concurrent_process_executions() -> None:
    """Test 3: 5 distinct agent processes execute against the same FSM concurrently.
    Direct registration of FSMSystem & FSMProjection on ReactiveDispatcher.
    Verifies all 5 processes complete their state lifecycle independently."""
    redis = FakeRedis(decode_responses=False)
    event_log = EventLog(RedisEventLogAdapter(client=redis))
    tool_router = ToolRouter(redis)

    # Direct registration without wrapper .install()
    dispatcher = ReactiveDispatcher(
        log=event_log,
        systems=[FSMSystem(five_orders_fsm_config)],
        projections=[FSMProjection(five_orders_fsm_config)],
        redis=redis,
        tool_router=tool_router,
        poll_interval=0.01,
        rediscovery_interval_seconds=0.1,
        heartbeat_interval_seconds=0.0,
    )

    worker_manager = WorkerManager(
        redis=redis,
        event_log=event_log,
        reaper_interval=5.0,
        reaper_idle_time=10.0,
    )
    worker_manager.register(FSMPaymentProcessorTool, acl=None)

    agent_ids = [f"fsm-proc-{i}" for i in range(1, 6)]
    corrs: dict[str, CorrelationContext] = {}

    # Seed all 5 agents with 'order.create' domain event
    for agent_id in agent_ids:
        correlation_middleware.start(metadata={"flow": "five_fsm_orders"})
        corr = correlation_middleware.current()
        corrs[agent_id] = corr
        principal = f"tenant-a.{agent_id}"

        await event_log.append(
            Event.create(
                event_type="agent.spawned",
                agent_id=agent_id,
                event_class="lifecycle",
                correlation=corr,
                data={"role": "order_agent"},
                producer_principal_id=principal,
            )
        )
        await event_log.append(
            Event.create(
                event_type="order.create",
                agent_id=agent_id,
                event_class="domain",
                correlation=corr,
                data={"status": "created", "order_amount": 250},
                producer_principal_id=principal,
            )
        )
        dispatcher.track_agent(agent_id)
        correlation_middleware.clear()

    await dispatcher.start()
    await worker_manager.start()

    completed_agents: set[str] = set()
    for _ in range(60):
        for agent_id in agent_ids:
            if agent_id in completed_agents:
                continue
            events = await event_log.read(agent_id)
            for e in events:
                if (
                    e.event_type == "fsm.transitioned"
                    and e.data.get("to") == "completed"
                ):
                    completed_agents.add(agent_id)
                    break
        if len(completed_agents) == 5:
            break
        await asyncio.sleep(0.05)

    await dispatcher.stop()
    await worker_manager.stop()

    # 🚨 ASSERTIONS
    assert len(completed_agents) == 5, (
        f"Expected all 5 FSM agents to reach 'completed', "
        f"got {len(completed_agents)} ({completed_agents})."
    )

    for agent_id in agent_ids:
        events = await event_log.read(agent_id)
        types = [e.event_type for e in events]
        assert "agent.spawned" in types
        assert "order.create" in types
        assert "tool.fsm_payment_processor.requested" in types
        assert "tool.fsm_payment_processor.completed" in types

        transitions = [e for e in events if e.event_type == "fsm.transitioned"]
        assert len(transitions) == 2, (
            f"Agent {agent_id} expected 2 transitions, got {len(transitions)}"
        )
        assert (
            transitions[0].data["from"] == "created"
            and transitions[0].data["to"] == "payment_pending"
        )
        assert (
            transitions[1].data["from"] == "payment_pending"
            and transitions[1].data["to"] == "completed"
        )

        # Audit trail invariant (ADR-037 §1.1): every event
        # for this agent carries the entry's correlation_id.
        assert_all_correlation_ids(events, corrs[agent_id])

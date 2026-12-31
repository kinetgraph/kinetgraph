# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The dispatcher's per-system trigger (ADR-096).

A system that declares ``interval_s`` runs when its deadline passes -- a
fixed step with no catch-up, so a sweep slower than its interval never
accumulates. An event-driven system (no ``interval_s``) runs when the
agent has new events, or when it reports ``has_pending_work()``. The due
set is evaluated once per tick, not per agent, and the blocking read
follows the next deadline.

The dispatcher's clock is driven by the test through an offset on top of
the real monotonic clock, so no assertion depends on wall-clock time and
the event loop keeps a moving clock.
"""

from __future__ import annotations

import time as _time

import fakeredis.aioredis
import pytest

from kntgraph.concordos.saga import SagaConfig, SagaStepConfig
from kntgraph.concordos.saga._timeout_system import SagaTimeoutSystem
from kntgraph.core.event import CorrelationContext, Event
from kntgraph.core.world import World
from kntgraph.core.world.components import ToolCallTTL
from kntgraph.infra.redis import RedisEventLogAdapter
from kntgraph.runner import _agent_tick
from kntgraph.runner import reactive as reactive_module
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.runner.tool_call_ttl_sweeper import ToolCallTTLSweeperSystem
from kntgraph.stream.event_log import EventLog

_REAL_MONOTONIC = _time.monotonic


# ---------------------------------------------------------------------------
# Systems
# ---------------------------------------------------------------------------


class _Recorder:
    """An event-driven system that records every invocation."""

    def __init__(self) -> None:
        self.runs = 0

    def __call__(self, world: World) -> list[Event]:
        self.runs += 1
        return []


class _Cyclic(_Recorder):
    """A time-driven system with a declared interval."""

    interval_s = 10.0


class _Pending(_Recorder):
    """An event-driven system that can report queued work."""

    def __init__(self) -> None:
        super().__init__()
        self.pending = False

    def has_pending_work(self) -> bool:
        return self.pending


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


@pytest.fixture
def clock(monkeypatch):
    """The dispatcher's monotonic clock, shifted by a controllable offset."""
    state = {"offset": 0.0}
    monkeypatch.setattr(
        reactive_module.time,
        "monotonic",
        lambda: state["offset"] + _REAL_MONOTONIC(),
    )
    return state


def _dispatcher(systems: list[object]) -> tuple[ReactiveDispatcher, EventLog]:
    """A dispatcher over fakeredis with ``systems`` registered."""
    client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    log = EventLog(RedisEventLogAdapter(client=client))
    dispatcher = ReactiveDispatcher(
        log=log,
        systems=systems,  # type: ignore[arg-type]
        projections=[],
        redis=client,
    )
    return dispatcher, log


async def _append(log: EventLog, agent_id: str) -> None:
    """Append one domain event for ``agent_id``."""
    await log.append(
        Event.create(
            event_type="test.event",
            agent_id=agent_id,
            event_class="domain",
            data={},
            correlation=CorrelationContext.new(),
        )
    )


# ---------------------------------------------------------------------------
# Event-driven systems
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_event_driven_system_runs_only_when_the_agent_has_new_events() -> None:
    """No new events, no run; new events, one run; idle again, no run."""
    system = _Recorder()
    dispatcher, log = _dispatcher([system])
    dispatcher.track_agent("a-1")

    assert await dispatcher.dispatch_once() == 0
    assert system.runs == 0

    await _append(log, "a-1")
    await dispatcher.dispatch_once()
    assert system.runs == 1

    await dispatcher.dispatch_once()
    assert system.runs == 1


@pytest.mark.asyncio
async def test_a_system_with_pending_work_runs_on_an_idle_tick() -> None:
    """Queued work is the third trigger: it runs without new events."""
    system = _Pending()
    dispatcher, _log = _dispatcher([system])
    dispatcher.track_agent("a-1")

    await dispatcher.dispatch_once()
    assert system.runs == 0

    system.pending = True
    await dispatcher.dispatch_once()
    assert system.runs == 1


# ---------------------------------------------------------------------------
# Time-driven systems
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_time_driven_system_runs_when_due_and_not_on_every_tick(
    clock,
) -> None:
    """First tick runs it; inside the interval it idles; at the deadline it runs."""
    system = _Cyclic()
    dispatcher, _log = _dispatcher([system])
    dispatcher.track_agent("a-1")

    await dispatcher.dispatch_once()
    assert system.runs == 1

    clock["offset"] += 5.0
    await dispatcher.dispatch_once()
    assert system.runs == 1

    clock["offset"] += 5.0
    await dispatcher.dispatch_once()
    assert system.runs == 2


@pytest.mark.asyncio
async def test_the_due_set_is_evaluated_once_per_tick(clock) -> None:
    """Two agents on one tick both run the due system; the deadline advances once.

    Evaluating due-ness per agent would advance the deadline on the first
    agent and leave the second one out of the run.
    """
    system = _Cyclic()
    dispatcher, _log = _dispatcher([system])
    dispatcher.track_agent("a-1")
    dispatcher.track_agent("a-2")

    await dispatcher.dispatch_once()
    assert system.runs == 2

    clock["offset"] += 5.0
    await dispatcher.dispatch_once()
    assert system.runs == 2


@pytest.mark.asyncio
async def test_the_next_deadline_bounds_the_blocking_read(clock) -> None:
    """``_next_due_in`` is the remaining time, and it never exceeds the fallback."""
    system = _Cyclic()
    dispatcher, _log = _dispatcher([system])
    dispatcher.track_agent("a-1")

    await dispatcher.dispatch_once()

    assert _agent_tick.next_due_in(dispatcher) == pytest.approx(10.0, abs=0.5)

    clock["offset"] += 4.0
    assert _agent_tick.next_due_in(dispatcher) == pytest.approx(6.0, abs=0.5)


# ---------------------------------------------------------------------------
# The derived cadences
# ---------------------------------------------------------------------------


def test_the_saga_timeout_system_derives_its_interval_from_its_deadlines() -> None:
    """The smallest deadline it enforces drives the sweep rate."""
    system = SagaTimeoutSystem(
        {
            "slow": SagaConfig(name="slow", steps=(), saga_timeout_ms=300_000),
            "tight": SagaConfig(
                name="tight",
                steps=(
                    SagaStepConfig(
                        name="approve",
                        tool_name=None,
                        approval_timeout_ms=4_000,
                    ),
                ),
                saga_timeout_ms=60_000,
            ),
        }
    )

    # min(300 s, 60 s, 4 s) / 4 = 1 s
    assert system.interval_s == pytest.approx(1.0)


def test_the_saga_timeout_system_clamps_a_tiny_deadline_to_the_floor() -> None:
    """A deadline that would spin the loop is clamped."""
    system = SagaTimeoutSystem(
        {"tiny": SagaConfig(name="tiny", steps=(), saga_timeout_ms=100)}
    )

    assert system.interval_s == pytest.approx(0.1)


def test_the_auto_installed_sweeper_receives_the_dispatcher_ttl() -> None:
    """The dispatcher hands its ``tool_ttls`` to the sweeper it installs.

    Without the wiring the sweeper cannot derive a cadence and falls back
    to the ceiling, so this pins the parameter actually being used.
    """
    client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    log = EventLog(RedisEventLogAdapter(client=client))
    dispatcher = ReactiveDispatcher(
        log=log,
        systems=[],
        projections=[],
        redis=client,
        tool_ttls=ToolCallTTL(default_ttl_seconds=8.0),
    )

    sweeper = next(
        system
        for system in dispatcher.systems
        if isinstance(system, ToolCallTTLSweeperSystem)
    )

    # 8 s / 4 = 2 s -- the ceiling (5 s) would mean the TTL never arrived.
    assert sweeper.interval_s == pytest.approx(2.0)


def test_the_ttl_sweeper_derives_its_interval_from_its_ttl() -> None:
    """The TTL it enforces drives the sweep rate; no TTL keeps the ceiling."""
    with_ttl = ToolCallTTLSweeperSystem(ttl=ToolCallTTL(default_ttl_seconds=8.0))
    without_ttl = ToolCallTTLSweeperSystem()

    assert with_ttl.interval_s == pytest.approx(2.0)
    assert without_ttl.interval_s == pytest.approx(5.0)

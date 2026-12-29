# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Skipping agents that have nothing due (ADR-096 §5).

An idle sweep used to load every tracked agent's pickled World to find out
that nothing had expired. Now the dispatcher probes the cheap cursor first
and keeps the agent out entirely when it has no new events, no system
reports pending work, and the deadline its last sweep recorded is still in
the future.

The store counts its loads, so "the World was not loaded" is observable.
The clock is the real monotonic clock plus a controllable offset, so the
event loop keeps a moving clock and no assertion depends on wall time.
"""

from __future__ import annotations

import time as _time
from datetime import UTC, datetime, timedelta

import fakeredis.aioredis
import pytest

from kntgraph.concordos.saga import SagaConfig
from kntgraph.concordos.saga._components import SagaProgressComponent
from kntgraph.concordos.saga._timeout_system import SagaTimeoutSystem
from kntgraph.core.event import CorrelationContext, Event
from kntgraph.core.world import World
from kntgraph.core.world.components import ToolCallRequest
from kntgraph.infra.redis import RedisEventLogAdapter
from kntgraph.infra.world_checkpoint import WorldCheckpoint
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.runner.tool_call_ttl_sweeper import ToolCallTTLSweeperSystem
from kntgraph.stream.event_log import EventLog
from kntgraph.testing.world_builder import AgentViewBuilder, WorldBuilder

_REAL_MONOTONIC = _time.monotonic


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class _CountingStore:
    """A world store that counts loads and cursor probes."""

    def __init__(self, cursors: dict[str, str] | None = None) -> None:
        self.loads = 0
        self.probes = 0
        self._cursors: dict[str, str] = dict(cursors or {})

    async def load(self, agent_id: str) -> WorldCheckpoint:
        self.loads += 1
        return WorldCheckpoint(
            world=World.empty(),
            last_stream_id=self._cursors.get(agent_id, "-"),
        )

    async def load_cursor(self, agent_id: str) -> str | None:
        self.probes += 1
        return self._cursors.get(agent_id)

    async def save(self, agent_id: str, ckpt: WorldCheckpoint) -> None:
        self._cursors[agent_id] = ckpt.last_stream_id


class _DeadlineSystem:
    """A time-driven system that reports a deadline ``seconds`` ahead."""

    interval_s = 10.0

    def __init__(self, seconds: float | None) -> None:
        self.seconds = seconds
        self.runs = 0

    def __call__(self, world: World) -> list[Event]:
        self.runs += 1
        return []

    def seconds_until_next_deadline(self, world: World, agent_id: str) -> float | None:
        return self.seconds


class _PendingSystem:
    """An event-driven system that can report queued work."""

    def __init__(self) -> None:
        self.pending = False
        self.runs = 0

    def __call__(self, world: World) -> list[Event]:
        self.runs += 1
        return []

    def has_pending_work(self) -> bool:
        return self.pending


@pytest.fixture
def clock(monkeypatch):
    """The monotonic clock every module reads, shifted by an offset."""
    state = {"offset": 0.0}
    monkeypatch.setattr(_time, "monotonic", lambda: state["offset"] + _REAL_MONOTONIC())
    return state


def _dispatcher(
    store: _CountingStore, systems: list[object]
) -> tuple[ReactiveDispatcher, EventLog]:
    """A dispatcher over fakeredis with ``systems`` and a counting store."""
    client = fakeredis.aioredis.FakeRedis(decode_responses=False)
    log = EventLog(RedisEventLogAdapter(client=client))
    dispatcher = ReactiveDispatcher(
        log=log,
        systems=systems,  # type: ignore[arg-type]
        projections=[],
        redis=client,
        world_store=store,  # type: ignore[arg-type]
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
# The skip
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_idle_agent_with_nothing_pending_is_not_loaded() -> None:
    """The first sweep loads it; the next idle tick does not touch its World."""
    store = _CountingStore({"a-1": "-"})
    system = _DeadlineSystem(None)
    dispatcher, _log = _dispatcher(store, [system])
    dispatcher.track_agent("a-1")

    await dispatcher.dispatch_once()
    assert store.loads == 1
    assert system.runs == 1

    await dispatcher.dispatch_once()
    assert store.loads == 1
    assert system.runs == 1
    assert store.probes >= 2


@pytest.mark.asyncio
async def test_an_agent_with_a_future_deadline_is_skipped_until_it_passes(
    clock,
) -> None:
    """A deadline in the future keeps the agent out; when it passes, it is swept."""
    store = _CountingStore({"a-1": "-"})
    system = _DeadlineSystem(30.0)
    dispatcher, _log = _dispatcher(store, [system])
    dispatcher.track_agent("a-1")

    await dispatcher.dispatch_once()
    assert system.runs == 1

    await dispatcher.dispatch_once()
    assert system.runs == 1
    assert store.loads == 1

    clock["offset"] += 31.0
    await dispatcher.dispatch_once()
    assert system.runs == 2
    assert store.loads == 2


@pytest.mark.asyncio
async def test_an_agent_with_new_events_is_never_skipped() -> None:
    """New events always load the World, whatever the deadlines say."""
    store = _CountingStore({"a-1": "-"})
    system = _PendingSystem()  # event-driven: no interval_s
    dispatcher, log = _dispatcher(store, [system])
    dispatcher.track_agent("a-1")

    await dispatcher.dispatch_once()
    assert store.loads == 1
    assert system.runs == 0  # nothing to do yet

    await _append(log, "a-1")
    await dispatcher.dispatch_once()

    assert store.loads == 2
    assert system.runs == 1


@pytest.mark.asyncio
async def test_a_system_with_pending_work_keeps_the_agent_loaded() -> None:
    """Pending work is in-memory, so it forces the load on an idle tick."""
    store = _CountingStore({"a-1": "-"})
    system = _PendingSystem()
    dispatcher, _log = _dispatcher(store, [system])
    dispatcher.track_agent("a-1")

    await dispatcher.dispatch_once()
    assert store.loads == 1
    assert system.runs == 0  # idle and nothing queued

    system.pending = True
    await dispatcher.dispatch_once()
    assert store.loads == 2
    assert system.runs == 1


@pytest.mark.asyncio
async def test_an_agent_without_a_cursor_falls_back_to_the_full_load() -> None:
    """A store without a cursor key keeps today's behaviour."""
    store = _CountingStore()
    system = _DeadlineSystem(None)
    dispatcher, _log = _dispatcher(store, [system])
    dispatcher.track_agent("a-1")

    await dispatcher.dispatch_once()
    await dispatcher.dispatch_once()

    assert store.loads == 2  # the probe answered None, so both ticks loaded
    assert store.probes >= 2


# ---------------------------------------------------------------------------
# The two framework systems report their deadlines
# ---------------------------------------------------------------------------


def _saga_world(started_at: datetime) -> World:
    """A world with one agent running a forward saga."""
    saga = SagaProgressComponent(
        saga_id="saga-1",
        saga_name="flow",
        current_step="charge",
        direction="forward",
        step_order=("charge",),
        step_states={"charge": "pending"},
        step_results={},
        compensate_stack=(),
        started_at=started_at,
    )
    view = AgentViewBuilder("a-1").with_component(saga).build()
    return WorldBuilder().with_agent(view).build()


def test_the_saga_timeout_system_reports_the_saga_deadline() -> None:
    """An in-flight forward saga reports its remaining time."""
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    system = SagaTimeoutSystem(
        {"flow": SagaConfig(name="flow", steps=(), saga_timeout_ms=60_000)},
        now=lambda: now,
    )
    world = _saga_world(now - timedelta(seconds=10))

    assert system.seconds_until_next_deadline(world, "a-1") == pytest.approx(50.0)


def test_the_saga_timeout_system_reports_nothing_without_a_saga() -> None:
    """An agent with no forward saga has no deadline to report."""
    system = SagaTimeoutSystem(
        {"flow": SagaConfig(name="flow", steps=(), saga_timeout_ms=60_000)}
    )
    world = WorldBuilder().with_agent(AgentViewBuilder("a-1").build()).build()

    assert system.seconds_until_next_deadline(world, "a-1") is None


def test_the_ttl_sweeper_reports_the_next_expiry() -> None:
    """An unresolved request reports its remaining TTL."""
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    request = ToolCallRequest(
        request_event_id="req-1",
        tool_name="emit",
        agent_id="a-1",
        params={},
        requested_at=now,
        expires_at=now + timedelta(seconds=20),
    )
    view = AgentViewBuilder("a-1").with_tool_request(request).build()
    system = ToolCallTTLSweeperSystem(now=now)

    assert system.seconds_until_next_deadline({"a-1": view}, "a-1") == pytest.approx(
        20.0
    )


def test_the_ttl_sweeper_reports_nothing_without_requests() -> None:
    """An agent with no unresolved request has no deadline to report."""
    system = ToolCallTTLSweeperSystem(now=datetime(2026, 12, 29, 12, 0, tzinfo=UTC))
    view = AgentViewBuilder("a-1").build()

    assert system.seconds_until_next_deadline({"a-1": view}, "a-1") is None

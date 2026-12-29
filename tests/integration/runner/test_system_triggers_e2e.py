# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""End-to-end coverage of the per-system trigger against a real Redis (ADR-096).

The unit tests drive ``dispatch_once`` over fakeredis; these drive the real
loop (``start`` / ``_wake_once`` / the blocking ``subscribe``) against the
Redis the integration suite provides, so the cursor key, the checkpoint
payload and the wake path are the production ones.

What is pinned end to end:

  - an event-driven system reacts to an event and stays quiet while the
    log is silent;
  - a time-driven system (the real TTL sweeper, with the TTL the dispatcher
    handed it) resolves an orphan request on its own cadence;
  - an idle agent is not loaded: the cursor probe answers, the World is not
    fetched.

The waits are guards, not timing assertions.
"""

from __future__ import annotations

import asyncio

import pytest

from kntgraph.core.event import CorrelationContext, Event
from kntgraph.core.world import World
from kntgraph.core.world.components import ToolCallTTL
from kntgraph.infra.redis import RedisEventLogAdapter
from kntgraph.infra.redis._world_checkpoint import RedisWorldCheckpointStorage
from kntgraph.infra.world_checkpoint import IncrementalWorldStore
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.stream.event_log import EventLog

pytestmark = [pytest.mark.asyncio]

_GUARD_S = 10.0


# ---------------------------------------------------------------------------
# Harness
# ---------------------------------------------------------------------------


class _Recorder:
    """An event-driven system that records every invocation."""

    def __init__(self) -> None:
        self.runs = 0

    def __call__(self, world: World) -> list[Event]:
        self.runs += 1
        return []


class _CountingStore:
    """A proxy over the real store that counts loads and cursor probes."""

    def __init__(self, inner: IncrementalWorldStore) -> None:
        self._inner = inner
        self.loads = 0
        self.probes = 0

    async def load(self, agent_id: str):
        self.loads += 1
        return await self._inner.load(agent_id)

    async def load_cursor(self, agent_id: str):
        self.probes += 1
        return await self._inner.load_cursor(agent_id)

    def __getattr__(self, name: str):
        return getattr(self._inner, name)


def _dispatcher(
    client,
    systems: list[object],
    *,
    tool_ttls: ToolCallTTL | None = None,
    store: object | None = None,
) -> tuple[ReactiveDispatcher, EventLog]:
    """A dispatcher over the real Redis with a short, test-sized cadence."""
    log = EventLog(RedisEventLogAdapter(client=client))
    dispatcher = ReactiveDispatcher(
        log=log,
        systems=systems,  # type: ignore[arg-type]
        projections=[],
        redis=client,
        world_store=store,  # type: ignore[arg-type]
        tool_ttls=tool_ttls,
        poll_interval=0.05,
        rediscovery_interval_seconds=0.2,
        fallback_poll_interval=0.2,
        heartbeat_interval_seconds=0.0,
    )
    return dispatcher, log


def _real_store(client) -> IncrementalWorldStore:
    """The production store over the integration Redis."""
    return IncrementalWorldStore(
        RedisWorldCheckpointStorage(client, key_prefix="trigger-e2e:")
    )


async def _until(condition, *, timeout_s: float = _GUARD_S) -> None:
    """Poll ``condition`` until it holds; the timeout is a guard."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        if await condition():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"the condition never held within {timeout_s}s (guard)")


def _request(agent_id: str, tool_name: str) -> Event:
    """A tool request that will never be completed (an orphan)."""
    return Event.create(
        event_type=f"tool.{tool_name}.requested",
        agent_id=agent_id,
        event_class="domain",
        data={"params": {}},
        correlation=CorrelationContext.new(),
    )


# ---------------------------------------------------------------------------
# Event-driven systems
# ---------------------------------------------------------------------------


async def test_an_event_driven_system_reacts_and_then_stays_quiet(clean_redis) -> None:
    """One event, one run; a silent log afterwards runs it no more."""
    system = _Recorder()
    dispatcher, log = _dispatcher(clean_redis, [system])
    dispatcher.track_agent("a-1")
    await dispatcher.start()
    try:
        await log.append(
            Event.create(
                event_type="test.event",
                agent_id="a-1",
                event_class="domain",
                data={},
                correlation=CorrelationContext.new(),
            )
        )

        async def _ran() -> bool:
            return system.runs >= 1

        await _until(_ran)
        runs_after_event = system.runs

        # Silent log: several fallback intervals, no new run.
        await asyncio.sleep(0.6)
        assert system.runs == runs_after_event
    finally:
        await dispatcher.stop()


# ---------------------------------------------------------------------------
# Time-driven systems
# ---------------------------------------------------------------------------


async def test_the_ttl_sweeper_resolves_an_orphan_on_its_cadence(clean_redis) -> None:
    """The real sweeper, with the dispatcher's TTL, emits ``ttl_expired``."""
    dispatcher, log = _dispatcher(
        clean_redis,
        [],
        tool_ttls=ToolCallTTL(default_ttl_seconds=0.4),
    )
    dispatcher.track_agent("a-1")
    await dispatcher.start()
    try:
        await log.append(_request("a-1", "emit"))

        async def _resolved() -> bool:
            events = await log.read("a-1")
            return any(
                event.event_type == "tool.emit.failed"
                and event.data.get("error") == "ttl_expired"
                for event in events
            )

        await _until(_resolved)
    finally:
        await dispatcher.stop()


# ---------------------------------------------------------------------------
# The agent skip
# ---------------------------------------------------------------------------


async def test_an_idle_agent_is_probed_but_not_loaded(clean_redis) -> None:
    """After the first sweep, an idle agent costs a cursor probe, not a load."""
    store = _CountingStore(_real_store(clean_redis))
    dispatcher, log = _dispatcher(clean_redis, [], store=store)
    dispatcher.track_agent("a-1")
    await dispatcher.start()
    try:
        await log.append(
            Event.create(
                event_type="test.event",
                agent_id="a-1",
                event_class="domain",
                data={},
                correlation=CorrelationContext.new(),
            )
        )

        async def _checkpointed() -> bool:
            return await store.load_cursor("a-1") is not None

        await _until(_checkpointed)
        # The real store wrote the cursor key, so the probe can answer.
        loads_after_first_sweep = store.loads
        probes_before_idle = store.probes

        await asyncio.sleep(0.6)

        assert store.loads == loads_after_first_sweep
        assert store.probes > probes_before_idle
    finally:
        await dispatcher.stop()

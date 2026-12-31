# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""
runner._agent_tick -- the per-agent tick helpers of the dispatcher (ADR-096).

The trigger selection, the agent skip and the idle path live here so
``reactive.py`` stays about orchestration: which agents to dispatch, in
what order, and what to do with what comes back. Every function takes the
dispatcher, the way ``_checkpoint_io`` and ``_systems_runner`` do.

The three triggers, in one place:

  - **events** -- the agent has new events in the log;
  - **interval** -- the system declares ``interval_s`` and its deadline
    has passed (a fixed step, no catch-up);
  - **pending work** -- the system reports queued results from an earlier
    async drain.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from ..core.system import WorldSystem
from ._checkpoint_io import fetch_new_events as _fetch_new_events_fn
from ._systems_runner import run_systems_and_persist as _run_systems_and_persist_fn

if TYPE_CHECKING:
    from ..core.event import Event
    from ..core.event.correlation import CorrelationContext
    from ..infra.world_checkpoint import WorldCheckpoint
    from .reactive import ReactiveDispatcher

__all__ = [
    "agent_needs_a_sweep",
    "anchor_event",
    "begin_tick",
    "has_pending_work",
    "load_agent",
    "next_due_in",
    "run_idle",
    "systems_for_agent",
]


def has_pending_work(system: WorldSystem) -> bool:
    """True when ``system`` reports queued work (ADR-096 §2.3).

    The third trigger: a system that queued results in an earlier drain
    has to run even on a tick with no new events.
    """
    probe = getattr(system, "has_pending_work", None)
    return bool(probe()) if callable(probe) else False


def anchor_event(correlation: CorrelationContext) -> Event:
    """Build a synthetic anchor ``Event`` from a stored correlation.

    The dispatcher's idle-tick path passes it to
    ``correlation_middleware.continue_from``. The ``event_id`` is
    irrelevant to ``continue_from`` (only the correlation metadata
    flows); a fresh UUID per call keeps two consecutive idle ticks from
    sharing an anchor id.
    """
    from datetime import UTC, datetime
    from uuid import uuid4

    from ..core.event import Event as _Event

    return _Event.create(
        event_type="knt.dispatcher.anchor",
        agent_id="_dispatcher_",
        event_class="lifecycle",
        correlation=correlation,
        event_id=uuid4(),
        timestamp=datetime.now(tz=UTC),
    )


def begin_tick(dispatcher: ReactiveDispatcher) -> None:
    """Compute, once per tick, which time-driven systems are due.

    A system that declares ``interval_s`` runs when its deadline passes,
    and its next deadline is ``now + interval_s`` -- a fixed step with no
    catch-up, so a sweep slower than its interval never accumulates
    (ADR-096 §2.5). The set is computed here, once per tick, because the
    per-agent path must not re-evaluate it.
    """
    now = time.monotonic()
    due: set[int] = set()
    for system in dispatcher._systems:
        interval = getattr(system, "interval_s", None)
        if interval is None:
            continue
        key = id(system)
        if now >= dispatcher._next_due_at.get(key, now):
            due.add(key)
            dispatcher._next_due_at[key] = now + interval
    dispatcher._tick_due = frozenset(due)


def systems_for_agent(
    dispatcher: ReactiveDispatcher, *, has_new_events: bool
) -> tuple[WorldSystem, ...]:
    """The systems this agent's dispatch runs on the current tick.

    A time-driven system runs only when it is due (the tick-level set);
    an event-driven system -- one that declares no ``interval_s`` -- runs
    when the agent has new events or when it reports pending work.
    """
    selected: list[WorldSystem] = []
    for system in dispatcher._systems:
        if id(system) in dispatcher._tick_due:
            selected.append(system)
            continue
        if getattr(system, "interval_s", None) is not None:
            continue
        if has_new_events or has_pending_work(system):
            selected.append(system)
    return tuple(selected)


def agent_needs_a_sweep(dispatcher: ReactiveDispatcher, agent_id: str) -> bool:
    """True when an idle tick has to load this agent's World (ADR-096 §5).

    Pending work is in-memory, so it needs no World. The cyclic deadlines
    come from the cache the agent's last sweep left behind; an agent that
    was never swept is swept once.
    """
    if any(has_pending_work(system) for system in dispatcher._systems):
        return True
    deadline = dispatcher._next_check_at.get(agent_id)
    if deadline is None:
        return True
    return deadline <= time.monotonic()


def next_due_in(dispatcher: ReactiveDispatcher) -> float:
    """Seconds until the next time-driven system is due.

    ``inf`` when no time-driven system has a pending deadline, which
    leaves the fallback interval as the only bound on the blocking read.
    """
    now = time.monotonic()
    pending = [at - now for at in dispatcher._next_due_at.values() if at > now]
    return min(pending) if pending else float("inf")


async def load_agent(
    dispatcher: ReactiveDispatcher, agent_id: str
) -> tuple[WorldCheckpoint, list[Event], str] | None:
    """The agent's checkpoint and its new events, or ``None`` to skip it.

    The cheap cursor probe comes first (ADR-068 §3.5 P5b): an agent with
    no new events and nothing due never needs its World loaded (ADR-096
    §5). A store without a cursor key falls back to the full load, as
    before the cursor split.
    """
    probe = getattr(dispatcher._world_store, "load_cursor", None)
    cursor = await probe(agent_id) if probe is not None else None
    if cursor is None:
        ckpt = await dispatcher._world_store.load(agent_id)
        new_events, new_last_stream_id = await _fetch_new_events_fn(
            dispatcher, agent_id, ckpt.last_stream_id
        )
        return ckpt, new_events, new_last_stream_id
    new_events, new_last_stream_id = await _fetch_new_events_fn(
        dispatcher, agent_id, cursor
    )
    if not new_events and not agent_needs_a_sweep(dispatcher, agent_id):
        return None
    ckpt = await dispatcher._world_store.load(agent_id)
    return ckpt, new_events, new_last_stream_id


async def run_idle(
    dispatcher: ReactiveDispatcher,
    agent_id: str,
    ckpt: WorldCheckpoint,
    selected: tuple[WorldSystem, ...],
) -> None:
    """Run ``selected`` on an idle tick, preserving the flow correlation.

    No new events from the log; the systems still run (a due sweeper may
    have orphans to evict, or a system may have queued work from a prior
    async drain -- ADR-049). The fold is a no-op and the cursor is not
    advanced. The correlation comes from the agent's view (the projection
    keeps it in sync with the EventLog), so ``continue_from`` mints a
    fresh ``span_id`` while keeping the ``correlation_id``.
    """
    from ..core.event import correlation_middleware

    last_view = ckpt.world.get_agent(agent_id)
    last_corr = last_view.last_event_correlation if last_view is not None else None
    if last_corr is not None:
        correlation_middleware.continue_from(anchor_event(last_corr))
        try:
            await _run_systems_and_persist_fn(
                dispatcher,
                agent_id=agent_id,
                world=ckpt.world,
                last_stream_id=ckpt.last_stream_id,
                new_event_count=0,
                new_events=[],
                systems=selected,
            )
        finally:
            correlation_middleware.clear()
        return
    await _run_systems_and_persist_fn(
        dispatcher,
        agent_id=agent_id,
        world=ckpt.world,
        last_stream_id=ckpt.last_stream_id,
        new_event_count=0,
        new_events=[],
        systems=selected,
    )

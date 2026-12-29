# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""
Systems runner and persistence helpers for the reactive dispatcher.

The two functions that drive the per-tick systems pipeline
live here so the dispatcher's tick body stays flat.

- ``run_systems_and_persist`` is the full pipeline:
  route the new batch through the ``ToolRouter``, run the
  systems, re-fold the World with the system-emitted
  events (ADR-045 Slot GC), and persist the checkpoint.
- ``append_system_outgoing`` is the systems half on its
  own: invoke each system with the post-fold World and
  append the resulting events to the EventLog (and, when
  a ``ToolRouter`` is wired in, fan them out to the global
  tool queue right after the EventLog commit).

The functions are module-level rather than methods so
this module can be unit-tested in isolation. The
dispatcher passes ``self`` so the functions can read its
``_systems``, ``_log``, and ``_tool_router``.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, cast

from kntgraph.core.event import Event
from kntgraph.core.system import WorldSystem
from kntgraph.core.world import World

from ._folding import fold_with_systems

if TYPE_CHECKING:
    from kntgraph.runner.reactive import ReactiveDispatcher


__all__ = ["append_system_outgoing", "run_systems_and_persist"]


def _call_system(
    system: WorldSystem,
    world: World,
) -> list[Event] | Awaitable[list[Event]]:
    """
    Invoke ``system(world)`` per the ``WorldSystem``
    Protocol. The contract is strictly ``World -> list[Event]``
    — no side-channel event list, no ``new_events`` kwarg.

    The dispatcher MUST NOT pass the raw event batch to a
    system. Every system reads from the World (the post-fold
    projection) and emits a list of events; the dispatcher's
    tick loop appends those events to the EventLog and folds
    them into the next tick's World.
    """
    return system(world)


def _system_name(system: WorldSystem) -> str:
    """
    Resolve the cursor key for a system instance (ADR-074).

    Default: ``type(system).__name__``. Override via
    ``__cursor_key__`` ClassVar when the class name
    collides with another module's class, or when a stable
    identifier is needed across renames.
    """
    return getattr(system, "__cursor_key__", type(system).__name__)


def _advance_cursors_in_world(
    world: World,
    emitters: set[tuple[str, str]],
) -> World:
    """
    Advance the per-system cursor for each ``(system_name,
    agent_id)`` in ``emitters`` to the agent's current
    ``view.last_event_id`` (ADR-074).

    Returns a new ``World`` with the updated views.
    Cursors are not part of ``components``, so the
    ``storage`` field is unchanged — the cursor
    advancement is a pure view-level update.

    If ``emitters`` is empty, OR every emitter references
    an agent that has no view in the World (no anchor
    event), returns ``world`` unchanged (no allocation).
    """
    if not emitters:
        return world

    # Group emitters by agent_id for efficient per-view
    # updates.
    by_agent: dict[str, set[str]] = {}
    for sys_name, ag_id in emitters:
        by_agent.setdefault(ag_id, set()).add(sys_name)

    # Fast path: if no emitter has a corresponding view,
    # there is nothing to advance. Skip allocation.
    if not any(ag_id in world.views for ag_id in by_agent):
        return world

    new_views = dict(world.views)
    for ag_id, sys_names in by_agent.items():
        old_view = new_views.get(ag_id)
        if old_view is None:
            continue  # defensive
        if old_view.last_event_id is None:
            continue  # no anchor event
        new_cursors = dict(old_view.cursors)
        for sys_name in sys_names:
            new_cursors[sys_name] = old_view.last_event_id
        if new_cursors != old_view.cursors:
            new_views[ag_id] = replace(old_view, cursors=new_cursors)

    return World(tick=world.tick, storage=world.storage, views=new_views)


async def run_systems_and_persist(
    dispatcher: ReactiveDispatcher,
    agent_id: str,
    world: World,
    last_stream_id: str,
    new_event_count: int,
    new_events: list[Event],
    *,
    systems: Sequence[WorldSystem] | None = None,
) -> None:
    """Run the systems, append the resulting events,
    re-fold the World with the emitted events (the
    ADR-045 Slot GC step), and persist the checkpoint.

    Durability ordering: append before save. The crash
    window between append and save is closed by the
    EventLog dedupe on the next dispatch.

    The systems are run on the post-fold World (which
    already has the tool-call overlay applied). Their
    emitted events are appended to the EventLog AND used
    to update the World via :func:`fold_with_systems` so
    the completion-driven eviction rule in
    ``overlay_tool_calls`` removes any orphan request
    whose TTL was just enforced by the
    :class:`ToolCallTTLSweeperSystem`. The resulting
    World is the one persisted to the checkpoint (the
    next tick's fold starts from a clean slot).

    The systems run on EVERY tick, even when
    ``new_event_count == 0``. The
    :class:`ToolCallTTLSweeperSystem` is the primary
    motivation: an orphan request sits in the slot until
    its TTL expires, which may happen several ticks after
    the request was emitted; the dispatcher must run the
    sweeper on those ticks even if the EventLog has no
    new events for the agent. The ``dispatch_once``
    short-circuit on ``not new_events`` (line 261) only
    skips the full pipeline when the log has nothing to
    fold AND the per-agent store is the source of truth;
    for the in-process ``run_systems_and_persist`` path
    used here, the systems must always run.

    The ``new_event_count > 0`` guard is replaced by a
    check on the EventLog/router side only (the router
    fan-out happens once per batch; the system pipeline
    is decoupled from the per-batch new-event count).

    Checkpoint save is dirty-only (ADR-068 §3.5 P5c): the
    save runs when the cursor advanced (new events were
    consumed) or the systems emitted events (the World was
    re-folded by ``fold_with_systems``). A tick where both
    are empty skips the re-SET of an unchanged pickled
    World — the checkpoint on disk is already exactly what
    would be written.
    """
    from ._checkpoint_io import save_checkpoint

    # ADR-036 §2.5 + ADR-068 §3.6: route ``tool.*.requested``
    # events from the just-consumed batch BEFORE the systems
    # run. The second route (inside ``append_system_outgoing``)
    # covers events the systems themselves emit this tick.
    # The two routes do NOT double-deliver: a system-emitted
    # event is appended AFTER the systems run, so the route
    # here sees only the original batch.
    if dispatcher._tool_router is not None and new_events:
        await dispatcher._tool_router.route_batch(new_events)
    system_events = await append_system_outgoing(
        dispatcher, world, agent_id, return_events=True, systems=systems
    )
    dispatcher._next_check_at[agent_id] = _next_check_at(dispatcher, world, agent_id)
    # ADR-074: advance the per-system cursors BEFORE the
    # ``fold_with_systems`` re-fold so each cursor points
    # at the last event the world has SEEN at the moment
    # the system ran (i.e. the seed that triggered the
    # tick) -- NOT the event the system emitted (which is
    # about to be folded on the next line). The test
    # ``test_dispatcher_advances_cursor_after_system_emits``
    # pins this contract: ``view.cursors[<system>] ==
    # str(seed.event_id)`` even when the system emits
    # downstream events. ``append_system_outgoing``
    # populates ``_tick_runners`` with one entry per
    # ``(system_name, agent_id)`` pair; cross-agent
    # emissions add a separate entry for the target agent
    # so the cursor advances there too.
    if dispatcher._tick_runners:
        world = _advance_cursors_in_world(world, dispatcher._tick_runners)
    if system_events:
        world = fold_with_systems(dispatcher, world, system_events)
    # Dirty-only save (ADR-068 §3.5 P5c): the checkpoint is
    # re-persisted only when something actually changed — the
    # cursor advanced past consumed entries, or a system
    # emitted events that mutated the World (the ADR-045 Slot
    # GC re-fold). An idle tick with zero new events and zero
    # emitted events leaves the pickled World bit-for-bit
    # identical to the stored one; re-SETing it every tick
    # was the dominant idle payload of the dispatcher.
    if new_event_count > 0 or system_events:
        await save_checkpoint(dispatcher, agent_id, world, last_stream_id)


def _next_check_at(
    dispatcher: ReactiveDispatcher, world: World, agent_id: str
) -> float:
    """The monotonic time of the earliest deadline any system reports.

    ``inf`` when no system has a deadline for this agent, which lets the
    dispatcher skip it on the next idle tick without loading its World
    (ADR-096 §5).
    """
    soonest: float | None = None
    for system in dispatcher._systems:
        probe = getattr(system, "seconds_until_next_deadline", None)
        if not callable(probe):
            continue
        seconds = cast("float | None", probe(world, agent_id))
        if seconds is None:
            continue
        soonest = seconds if soonest is None else min(soonest, seconds)
    if soonest is None:
        return float("inf")
    return time.monotonic() + max(soonest, 0.0)


def _selected_systems(
    dispatcher: ReactiveDispatcher,
    systems: Sequence[WorldSystem] | None,
) -> Sequence[WorldSystem]:
    """The systems to run: the caller's selection, or every registered one.

    The legacy / test path calls ``append_system_outgoing`` without a
    selection and expects every system to run; the dispatcher's per-agent
    path (ADR-096) passes only the systems its trigger selected.
    """
    return dispatcher._systems if systems is None else systems


async def append_system_outgoing(
    dispatcher: ReactiveDispatcher,
    world: World,
    agent_id: str,
    *,
    return_events: bool = False,
    systems: Sequence[WorldSystem] | None = None,
) -> list[Event] | None:
    """Invoke every system with the post-fold World and
    append the resulting events to the log.

    Systems do NOT receive the triggering event -- they
    inspect the World via ``query_agents``.

    If a ``ToolRouter`` is wired in, every emitted
    ``tool.requested`` event is fanned out to the global
    tool queue right after the EventLog commit (ADR-036
    §2.5). The EventLog append happens first so the
    agent's history is the source of truth; the router
    copy is a best-effort transport to the worker pool.

    ``return_events``: when ``True`` (the
    :func:`run_systems_and_persist` path), the emitted
    events are returned to the caller so the World can be
    re-folded with them (ADR-045 Slot GC; see
    :func:`fold_with_systems`). When ``False`` (the legacy
    / test path), the events are appended to the log and
    discarded. The default is ``False`` to preserve the
    public contract for the existing tool-router tests.

    Note: ``agent_id`` is part of the signature for
    call-site symmetry with the original method; the
    systems read the agent identity from the World, not
    from the argument.
    """
    outgoing: list[Event] = []
    # ADR-074: track per-(system, agent) RUNNERS for cursor
    # advancement. Cursor advances when the system ran
    # (not when it emitted) so systems that filter or
    # no-op don't get stuck with a stale cursor. The
    # dispatcher declares the attribute in its
    # ``__init__`` (``set[tuple[str, str]]``); we
    # ``clear`` it here rather than re-assigning so the
    # type stays visible to pyright at the call site.
    dispatcher._tick_runners.clear()
    # The dispatcher (see ``ReactiveDispatcher._dispatch_for_agent``)
    # already opened a correlation scope and called
    # ``correlation_middleware.continue_from(...)`` so
    # ``correlation_middleware.current()`` returns the
    # correct flow correlation. We do NOT open another
    # scope here — that would shadow the dispatcher's
    # one with a fresh ``uuid4()`` (the bug the dispatcher
    # fix closes). Systems that need to emit events
    # during their tick MUST read the middleware as-is.
    for system in _selected_systems(dispatcher, systems):
        sys_name = _system_name(system)
        # Record the (system, agent) pair as a runner for
        # cursor advancement. We track the agent the
        # system was invoked for (= ``agent_id``); the
        # system may emit events for OTHER agents too, but
        # cursor advancement for those agents is handled
        # by the dispatcher emitting the events and the
        # per-agent cursor being read by that agent's next
        # tick.
        dispatcher._tick_runners.add((sys_name, agent_id))
        # Per the ``WorldSystem`` Protocol: systems receive
        # only the World (the post-fold projection). The
        # raw event batch is NOT threaded as a parameter;
        # systems read everything they need from the World
        # via ``view.cursors[<system>]`` vs ``view.last_event_id``
        # (cursor-based gating, ADR-074).
        out = _call_system(system, world)
        if not isinstance(out, list):
            out = await out
        if out:
            outgoing.extend(out)
            # Also track emitters (in addition to runners)
            # so we can advance cursors for agents that
            # were EMITTED TO (not just the agent we ran
            # for). Most systems emit for the agent they
            # were invoked for; cross-agent emission is
            # rare but supported.
            for event in out:
                dispatcher._tick_runners.add((sys_name, event.agent_id))
    if outgoing:
        await dispatcher._log.append_batch(outgoing)
        if dispatcher._tool_router is not None:
            await dispatcher._tool_router.route_batch(outgoing)
        # ADR-075 Tier 4: increment the compensation counter
        # once per ``*.compensation_started`` event appended.
        # Saga projections emit this event type per step
        # (ADR-069 §11.18.2) as the durable marker that the
        # rollback for that step has started; the suffix
        # match is intentional so future event types sharing
        # the same shape (e.g. nested saga compensation)
        # are counted the same way.
        sink = getattr(dispatcher, "_metrics_sink", None)
        if sink is not None:
            for event in outgoing:
                if event.event_type.endswith(".compensation_started"):
                    sink.incr_compensation_started()
        # ADR-069 §5.2: bridge ``*.dlq`` events from the
        # saga to the DeadLetterQueue. The saga stays
        # side-effect-free; this adapter is the only point
        # in the framework that turns the typed event into
        # a DLQ entry. ``DeadLetterQueue.append`` is
        # idempotent on ``<event_id>:<reason>``, so a retry
        # after a dispatcher restart is a no-op. When
        # ``_dlq`` is ``None`` (the operator did not wire a
        # DLQ), the writer short-circuits to ``[]``.
        from ._dlq_writer import append_dlq_events

        await append_dlq_events(outgoing, getattr(dispatcher, "_dlq", None))
    if return_events:
        return outgoing
    return None

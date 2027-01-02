# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
intent_router._sse -- the SSE poll-and-yield loop (ADR-065 §3.1 / §4.1).

``sse_event_stream`` is a pure async generator: it reads one agent's
EventLog from a cursor and yields one SSE frame per event, with a
``:heartbeat`` comment when the stream stays idle. It knows nothing
about FastAPI -- ``routes.register_sse_events`` wraps it in a
``StreamingResponse`` -- so the loop can be driven directly by tests.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import structlog

from ...core.event import Event
from ...core.event.codec import event_to_dict
from ...stream.event_log import EventLog

logger = structlog.get_logger()

#: How long an idle read sleeps before polling again. 100ms is fast enough
#: for an interactive stream without spinning the event loop.
_POLL_INTERVAL_S: float = 0.1


#: Idle SSE connections emit a ``:heartbeat`` comment at this cadence
#: so proxies and load balancers keep them open.
_SSE_HEARTBEAT_INTERVAL_S = 15.0

#: How long a blocking ``EventLog.subscribe`` read waits for new events.
_SSE_BLOCK_MS = 15_000


async def sse_event_stream(
    log: EventLog,
    agent_id: str,
    *,
    cursor: str,
    causation_filter: str | None = None,
    class_filter: str | None = None,
    heartbeat_interval_s: float = _SSE_HEARTBEAT_INTERVAL_S,
    block_ms: int = _SSE_BLOCK_MS,
) -> AsyncIterator[bytes]:
    """Yield SSE frames for ``agent_id``'s EventLog until the client goes away.

    The poll-and-yield loop reads with ``log.subscribe`` when the log
    offers it (the blocking read, ADR-068) and falls back to
    ``log.read`` otherwise. An empty batch emits a ``:heartbeat``
    comment once ``heartbeat_interval_s`` has elapsed. The generator
    ends when the client disconnects: ``CancelledError`` propagates.

    Args:
        log: The agent's EventLog.
        agent_id: The agent whose events are streamed.
        cursor: The stream cursor to start from (``"0"`` = everything).
        causation_filter: Only events whose ``causation_id`` matches.
        class_filter: Only events of this ``event_class``.
        heartbeat_interval_s: Idle cadence of the ``:heartbeat`` comment.
        block_ms: How long a blocking subscribe read waits.
    """
    last_heartbeat = asyncio.get_event_loop().time()
    while True:
        try:
            events = await _read_batch(log, agent_id, cursor, block_ms=block_ms)
        except asyncio.CancelledError:
            raise
        except _SSE_READ_ERRORS as e:
            logger.warning(
                "intent_router.sse_read_failed",
                agent_id=agent_id,
                error=str(e),
            )
            await asyncio.sleep(_POLL_INTERVAL_S)
            continue
        if not events:
            now = asyncio.get_event_loop().time()
            if now - last_heartbeat >= heartbeat_interval_s:
                yield b":heartbeat\n\n"
                last_heartbeat = now
            # An idle read must yield to the loop. A log whose read
            # returns immediately (the ``read`` fallback, an in-memory
            # log) would otherwise spin without ever suspending, so the
            # connection could not be cancelled.
            await asyncio.sleep(_POLL_INTERVAL_S)
            continue
        for ev in events:
            if not _keep(ev, causation_filter, class_filter):
                continue
            yield _sse_frame(ev)
            cursor = str(ev.event_id)
            last_heartbeat = asyncio.get_event_loop().time()


#: Read failures that mean "this read failed, retry after the poll
#: interval". Every other exception propagates to the caller.
_SSE_READ_ERRORS: tuple[type[BaseException], ...] = (
    ConnectionError,
    OSError,
    TimeoutError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
)


async def _read_batch(
    log: EventLog,
    agent_id: str,
    cursor: str,
    *,
    block_ms: int,
) -> list[Event]:
    # The blocking ``subscribe`` read (ADR-068) when the log offers it;
    # the plain ``read`` otherwise. ``"0"`` and an empty cursor both mean
    # "from the beginning of the stream".
    if hasattr(log, "subscribe"):
        cursors = {agent_id: cursor} if cursor not in ("", "0") else None
        _new_cursors, events = await log.subscribe(
            [agent_id],
            cursors=cursors,
            block_ms=block_ms,
        )
        return events
    start = "-" if cursor == "0" else f"({cursor}"
    return await log.read(agent_id, start=start, end="+")


def _keep(
    ev: Event,
    causation_filter: str | None,
    class_filter: str | None,
) -> bool:
    # An unset filter keeps every event; a set one keeps the exact match.
    if causation_filter is not None and str(ev.causation_id or "") != causation_filter:
        return False
    return class_filter is None or ev.event_class == class_filter


def _sse_frame(ev: Event) -> bytes:
    payload = event_to_dict(ev)
    return (
        f"event: {ev.event_type}\n"
        f"id: {ev.event_id}\n"
        f"data: {json.dumps(payload, default=str)}\n\n"
    ).encode()

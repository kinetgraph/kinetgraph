# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""``sse_event_stream`` — the poll-and-yield loop, driven directly (ADR-065 §3.1).

Driving the generator with ``__anext__`` keeps every branch
deterministic: an idle batch, a heartbeat, a second batch, the
``subscribe`` and ``read`` paths, a read failure and cancellation. The
endpoint's wiring is pinned in ``test_sse_subscribe.py``.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from kntgraph.api.intent_router._sse import sse_event_stream
from kntgraph.core.event import CorrelationContext, Event
from kntgraph.core.event.operational import OperationalEventType

AGENT = "agent-1"


def _domain(event_id: str, *, causation_id: str | None = None) -> Event:
    """A domain event with a stable id and optional causation."""
    return Event.domain_from(
        agent_id=AGENT,
        type=f"tool.fake.echo.{event_id}",
        data={"id": event_id},
        correlation=CorrelationContext.new(correlation_id=f"corr-{event_id}"),  # type: ignore[arg-type]
        event_id=event_id,  # type: ignore[arg-type]
        causation_id=causation_id,  # type: ignore[arg-type]
    )


def _lifecycle(event_id: str) -> Event:
    """An operational (lifecycle-class) event."""
    return Event.operation_from(
        agent_id=AGENT,
        type=OperationalEventType.IDLE,
        data={},
        correlation=CorrelationContext.new(),
        event_id=event_id,  # type: ignore[arg-type]
    )


class _ReadLog:
    """A log without ``subscribe``: the ``read`` fallback path."""

    def __init__(self, *batches: list[Event]) -> None:
        self._batches = list(batches)
        self.reads: list[tuple[str, str, str]] = []

    async def read(
        self,
        agent_id: str,
        start: str = "-",
        end: str = "+",
        count: int | None = None,
    ) -> list[Event]:
        self.reads.append((agent_id, start, end))
        return self._batches.pop(0) if self._batches else []


class _SubscribeLog:
    """A log with ``subscribe``: the blocking path (ADR-068)."""

    def __init__(self, *batches: list[Event]) -> None:
        self._batches = list(batches)
        self.calls: list[tuple[tuple[str, ...], dict[str, str] | None, int]] = []

    async def subscribe(
        self,
        agent_ids: list[str],
        *,
        cursors: dict[str, str] | None = None,
        block_ms: int = 0,
    ) -> tuple[dict[str, str], list[Event]]:
        self.calls.append((tuple(agent_ids), cursors, block_ms))
        return ({}, self._batches.pop(0) if self._batches else [])


async def _frame(stream, *, timeout: float = 2.0) -> bytes:
    """The next frame, or a timeout instead of a hang."""
    return await asyncio.wait_for(stream.__anext__(), timeout=timeout)


@pytest.mark.asyncio
async def test_events_are_framed_as_sse() -> None:
    """Each event yields one frame carrying type, id and canonical payload."""
    log = _ReadLog([_domain("evt-0"), _domain("evt-1")])

    stream = sse_event_stream(log, AGENT, cursor="0")  # type: ignore[arg-type]
    first = await _frame(stream)
    second = await _frame(stream)
    await stream.aclose()

    assert first.startswith(b"event: tool.fake.echo.evt-0\nid: evt-0\ndata: ")
    assert second.startswith(b"event: tool.fake.echo.evt-1\nid: evt-1\ndata: ")
    payload = json.loads(first.split(b"data: ", 1)[1])
    assert payload["agent_id"] == AGENT
    assert payload["data"] == {"id": "evt-0"}


@pytest.mark.asyncio
async def test_a_second_batch_is_read_after_the_first() -> None:
    """The loop keeps polling: the next batch's events follow the first."""
    log = _ReadLog([_domain("evt-0")], [_domain("evt-1")])

    stream = sse_event_stream(log, AGENT, cursor="0")  # type: ignore[arg-type]
    await _frame(stream)
    second = await _frame(stream)
    await stream.aclose()

    assert b"id: evt-1" in second
    assert log.reads[1][1] == "(evt-0"


@pytest.mark.asyncio
async def test_the_subscribe_path_is_used_when_the_log_offers_it() -> None:
    """A log with ``subscribe`` is read through it, with the cursor it was given."""
    log = _SubscribeLog([_domain("evt-0")])

    stream = sse_event_stream(log, AGENT, cursor="evt-prev", block_ms=5)  # type: ignore[arg-type]
    await _frame(stream)
    await stream.aclose()

    assert log.calls == [((AGENT,), {AGENT: "evt-prev"}, 5)]


@pytest.mark.asyncio
async def test_the_read_path_starts_from_the_beginning_for_cursor_zero() -> None:
    """``cursor="0"`` replays the visible window (``start="-"``)."""
    log = _ReadLog([_domain("evt-0")])

    stream = sse_event_stream(log, AGENT, cursor="0")  # type: ignore[arg-type]
    await _frame(stream)
    await stream.aclose()

    assert log.reads == [(AGENT, "-", "+")]


@pytest.mark.asyncio
async def test_an_idle_batch_heartbeats_once_the_interval_elapsed() -> None:
    """An idle stream emits a ``:heartbeat`` comment when the interval elapsed."""
    log = _ReadLog()

    stream = sse_event_stream(  # type: ignore[arg-type]
        log, AGENT, cursor="0", heartbeat_interval_s=0.0
    )
    frame = await _frame(stream)
    await stream.aclose()

    assert frame == b":heartbeat\n\n"


@pytest.mark.asyncio
async def test_an_idle_batch_within_the_interval_keeps_polling() -> None:
    """An idle batch inside the heartbeat interval polls again without a frame."""
    log = _ReadLog([], [_domain("evt-0")])

    stream = sse_event_stream(log, AGENT, cursor="0")  # type: ignore[arg-type]
    frame = await _frame(stream)
    await stream.aclose()

    assert b"id: evt-0" in frame
    assert len(log.reads) == 2


@pytest.mark.asyncio
async def test_the_causation_filter_drops_other_flows() -> None:
    """Only events whose ``causation_id`` matches are framed."""
    log = _ReadLog(
        [_domain("a-0", causation_id="root-a"), _domain("b-0", causation_id="root-b")],
        [_domain("a-1", causation_id="root-a")],
    )

    stream = sse_event_stream(  # type: ignore[arg-type]
        log, AGENT, cursor="0", causation_filter="root-a"
    )
    first = await _frame(stream)
    second = await _frame(stream)
    await stream.aclose()

    assert b"id: a-0" in first
    assert b"id: a-1" in second
    # The SSE ``id:`` line, not a bare substring: the frame carries the whole
    # event payload, and a random id in it (a correlation span, a UUID) can
    # contain "b-0" at a dash boundary -- which made this assertion flake.
    assert b"id: b-0" not in first + second


@pytest.mark.asyncio
async def test_the_event_class_filter_drops_other_classes() -> None:
    """Only events of the requested ``event_class`` are framed."""
    log = _ReadLog(
        [_domain("d-0"), _lifecycle("l-0")],
        [_domain("d-1")],
    )

    stream = sse_event_stream(  # type: ignore[arg-type]
        log, AGENT, cursor="0", class_filter="domain"
    )
    first = await _frame(stream)
    second = await _frame(stream)
    await stream.aclose()

    assert b"id: d-0" in first
    assert b"id: d-1" in second
    # Same precision as above: the ``id:`` line, not a bare substring.
    assert b"id: l-0" not in first + second


@pytest.mark.asyncio
async def test_a_read_failure_is_polled_again() -> None:
    """A transport failure is logged, slept on and polled again."""

    class _FlakyLog(_ReadLog):
        async def read(self, agent_id, start="-", end="+", count=None):  # type: ignore[no-untyped-def]
            if not self.reads:
                self.reads.append((agent_id, start, end))
                raise ConnectionError("stream read failed")
            return await super().read(agent_id, start=start, end=end, count=count)

    log = _FlakyLog([_domain("evt-0")])

    stream = sse_event_stream(log, AGENT, cursor="0")  # type: ignore[arg-type]
    frame = await _frame(stream)
    await stream.aclose()

    assert b"id: evt-0" in frame


@pytest.mark.asyncio
async def test_cancellation_propagates() -> None:
    """A cancelled read ends the stream: ``CancelledError`` is not swallowed."""

    class _CancelledLog:
        async def read(self, agent_id, start="-", end="+", count=None):  # type: ignore[no-untyped-def]
            raise asyncio.CancelledError

    stream = sse_event_stream(_CancelledLog(), AGENT, cursor="0")  # type: ignore[arg-type]

    with pytest.raises(asyncio.CancelledError):
        await _frame(stream)

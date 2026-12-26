# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
intent_router.routes -- FastAPI route installers.

Five installers, each taking the FastAPI primitives
(`FastAPI`, `Depends`, `Header`, `HTTPException`,
`Principal`), the framework dependencies (`EventLog`,
`WorkerManager`), and the `bind_principal_dependency`
closure as arguments. This keeps the helpers
transport-agnostic (they don't import FastAPI
themselves) and lets tests inject mocks.

  - `register_healthz(app, ...)`: ``GET /healthz``
    (the only endpoint that bypasses auth).
  - `register_list_tools(app, ..., worker_manager, auth)`:
    ``GET /agents/{id}/tools``.
  - `register_post_intent(app, ..., log, worker_manager, auth)`:
    ``POST /agents/{id}/intents`` — the main entry:
    validate, resolve target, emit
    `tool.<name>.requested`, return 202.
  - `register_get_status(app, ..., log, auth)`:
    ``GET /agents/{id}/events/{eid}/status`
    (the long-poll status endpoint, **deprecated**
    in v0.14 per ADR-065 §3.1 / §5.1; use
    `register_sse_events` for new code).
  - `register_sse_events(app, ..., log, auth)`:
    `GET /agents/{id}/events` — the SSE subscribe
    endpoint (ADR-065 §3.1 / §4.1). Streams the
    agent's EventLog from the cursor supplied by
    the client; each event carries the canonical
    payload, the `id` is the Redis Stream cursor
    (so the SSE standard `Last-Event-ID` reconnect
    semantics work out of the box).

The `auth` argument is the closure produced by
`bind_principal_dependency(verifier)`; it maps the
`X-API-Key` header to a `Principal`. Each installer
asserts that the principal's `agent_id` matches the
URL's `agent_id` (rejects 403 otherwise) — the same
pattern inlined 3x before the helper was extracted
(see `api.auth.check_agent_binding`).
"""

from __future__ import annotations

import asyncio
import json
import warnings
from collections.abc import AsyncIterator, Awaitable, Callable
from uuid import UUID

import structlog

from kntgraph.tools.manager import WorkerManager

from ...core._typing import (
    Dependable,
    HeaderParam,
    HTTPExceptionLike,
    RouterApp,
)
from ...core.event import Event
from ...core.event.codec import event_to_dict
from ...core.long_poll import DEFAULT_POLL_INTERVAL_S, await_terminal_event
from ...security import Principal
from ...stream.event_log import EventLog
from ..auth import check_agent_binding
from ..schemas import (
    HealthResponse,
    IntentRequest,
    IntentResponse,
    RejectionResponse,
    StatusResponse,
)
from ..schemas import (
    ToolDescriptor as ToolDescriptorSchema,
)
from .helpers import (
    _deterministic_event_id,
    _sanitize_idempotency_key,
)

logger = structlog.get_logger()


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
        events: list[Event] = []
        try:
            if hasattr(log, "subscribe"):
                cursors = {agent_id: cursor} if cursor and cursor != "0" else None
                _new_cursors, events = await log.subscribe(  # type: ignore[union-attr]
                    [agent_id],
                    cursors=cursors,
                    block_ms=block_ms,
                )
            else:
                start = "-" if cursor == "0" else f"({cursor}"
                events = await log.read(  # type: ignore[union-attr]
                    agent_id,
                    start=start,
                    end="+",
                )
        except asyncio.CancelledError:
            raise
        except (
            ConnectionError,
            OSError,
            TimeoutError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
        ) as e:
            logger.warning(
                "intent_router.sse_read_failed",
                agent_id=agent_id,
                error=str(e),
            )
            await asyncio.sleep(DEFAULT_POLL_INTERVAL_S)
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
            await asyncio.sleep(DEFAULT_POLL_INTERVAL_S)
            continue
        for ev in events:
            if (
                causation_filter is not None
                and str(ev.causation_id or "") != causation_filter
            ):
                continue
            if class_filter is not None and ev.event_class != class_filter:
                continue
            payload = event_to_dict(ev)
            yield (
                f"event: {ev.event_type}\n"
                f"id: {ev.event_id}\n"
                f"data: {json.dumps(payload, default=str)}\n\n"
            ).encode()
            cursor = str(ev.event_id)
            last_heartbeat = asyncio.get_event_loop().time()


# The shape of the closure produced by
# ``api.auth.bind_principal_dependency(verifier)``:
# an async callable usable as a FastAPI ``Depends``.
PrincipalDep = Callable[..., Awaitable[Principal]]


def register_healthz(
    app: RouterApp,
    FastAPI: type | None = None,
) -> None:
    """
    Install ``/healthz`` (the only endpoint that
    bypasses auth and rate limiting).

    `FastAPI` is accepted for signature symmetry with
    the other installers; the healthz endpoint does
    not need it.
    """

    @app.get(
        "/healthz",
        response_model=HealthResponse,
    )
    async def healthz() -> HealthResponse:
        return HealthResponse()


def register_list_tools(
    app: RouterApp,
    FastAPI: type | None = None,
    *,
    Depends: Dependable,
    Principal: type | None = None,
    worker_manager: WorkerManager | None = None,
    auth: PrincipalDep,
) -> None:
    """
    Install ``GET /agents/{agent_id}/tools`` (list the
    WorkerManager's registered tools, gated by the
    agent_id binding).
    """

    @app.get(
        "/agents/{agent_id}/tools",
        response_model=list[ToolDescriptorSchema],
    )
    async def list_tools(
        principal: Principal = Depends(auth),  # noqa: B008  # type: ignore[valid-type]
        agent_id: str = "",
    ) -> list[ToolDescriptorSchema]:
        """
        List the tools registered for this agent.

        The `agent_id` in the URL is the binding
        target; the `principal.agent_id` from the API
        key is the caller's identity. They must
        match — a key for `agent-X` cannot list
        tools for `agent-Y`.
        """
        check_agent_binding(principal, agent_id)
        descriptors = worker_manager.list_descriptors()  # type: ignore[union-attr]
        return [
            ToolDescriptorSchema(
                name=d.name,
                description=d.description,
                input_schema_json=d.input_schema_json,
            )
            for d in descriptors
        ]


def register_post_intent(
    app: RouterApp,
    FastAPI: type | None = None,
    *,
    Depends: Dependable,
    Header: HeaderParam,
    HTTPException: type[HTTPExceptionLike],
    Principal: type | None = None,
    log: EventLog | None = None,
    worker_manager: WorkerManager | None = None,
    auth: PrincipalDep,
) -> None:
    """
    Install ``POST /agents/{agent_id}/intents`` (the
    main entry: validate, resolve target, emit
    `tool.<name>.requested`, return 202).
    """

    @app.post(
        "/agents/{agent_id}/intents",
        response_model=IntentResponse,
        status_code=202,
        responses={
            404: {
                "model": RejectionResponse,
                "description": ("Tool or Role not registered for this agent_id."),
            },
            422: {
                "description": ("Request schema invalid."),
            },
        },
    )
    async def post_intent(
        agent_id: str,
        body: IntentRequest,
        principal: Principal = Depends(auth),  # noqa: B008  # type: ignore[valid-type]
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> IntentResponse:
        """
        Accept an intent. The router:
          1. checks the agent_id binding;
          2. resolves the tool/role;
          3. emits `tool.{name}.requested`;
          4. returns 202 + status URL.
        """
        check_agent_binding(principal, agent_id)
        # 0. Validate Idempotency-Key. Done BEFORE
        # any hashing so a malformed key cannot
        # inflate the hash input, and so the
        # 400 response is a clear client error
        # rather than a downstream 500. The helper
        # raises ``ValueError``; we convert to
        # HTTPException here so the transport
        # concern stays in the FastAPI scope.
        try:
            idempotency_key = _sanitize_idempotency_key(idempotency_key)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        # 1. Resolve target.
        if body.type == "tool.invoke":
            if not body.tool:
                raise HTTPException(
                    status_code=422,
                    detail=("'tool' is required when type='tool.invoke'"),
                )
            # The gateway emits the
            # ``tool.<name>.requested`` event
            # **unconditionally** — even for tools
            # not in the ``WorkerManager``. The
            # registration check (gate 1 of the
            # three-gate ACL model, ADR-060 §3.0)
            # moves to the dispatcher (the
            # ``IntentResolutionSystem``,
            # ADR-039 §2.2 step 2) where it is
            # enforced alongside the RBAC and
            # persona checks. On rejection the
            # dispatcher emits
            # ``intent.validation_failed`` with the
            # canonical reason string
            # (``tool_not_registered``); the client
            # learns of the failure via the SSE
            # subscribe stream.
            #
            # This change closes the gap flagged by
            # ADR-065 §3.2 / §5.1: previously the
            # gateway returned 404 with no event
            # emitted (ADR-012 §2.3), so the
            # EventLog stayed clean of attempts
            # that could never succeed and the
            # client learned of the failure
            # synchronously. The new model
            # (always emit, dispatcher validates)
            # gives the operator an audit trail,
            # makes idempotency work (two calls
            # with the same body dedupe on
            # ``event_id``), and unifies the
            # failure surface across all three
            # gates.
            event_type = f"tool.{body.tool}.requested"
            target = body.tool
        else:  # role.invoke
            if not body.role:
                raise HTTPException(
                    status_code=422,
                    detail=("'role' is required when type='role.invoke'"),
                )
            # Roles live outside the WorkerManager
            # (ADR-006). For v1 we treat any
            # `role` as a candidate; consumers
            # downstream (e.g. a Role registry)
            # validate further. We still emit a
            # `tool.{role}.requested` event so
            # downstream dispatchers don't have
            # to special-case Roles.
            event_type = f"tool.{body.role}.requested"
            target = body.role

        # 2. Deterministic event_id.
        event_id = _deterministic_event_id(
            agent_id=agent_id,
            type_=body.type,
            target=target,
            args=body.args,
            idempotency_key=idempotency_key or "",
        )

        # 3. Append to EventLog. The HTTP intent router
        # is the entry point of an external flow.
        # ``correlation_id`` is **derived from
        # ``event_id``** (ADR-065 §2.3, ADR-037 §2
        # requirement): the event_id is a UUID5 hash
        # of the deterministic request fields
        # (``agent_id``, ``type``, ``target``,
        # ``args``, ``idempotency_key``); using the
        # same hash for the correlation_id makes a
        # retry of the same request produce the same
        # correlation_id, so the audit trail stitches
        # the retry back to the original intent.
        #
        # ADR-037 §2 requires the caller to supply a
        # correlation context; we build it here at the
        # entry point instead of letting the framework
        # default it. The default would mint a fresh
        # UUID per call (the pre-fix bug) and break
        # the retry-audit-trail contract.
        from kntgraph.core.event import CorrelationContext

        correlation = CorrelationContext.new(
            correlation_id=UUID(event_id),
        )
        event = Event.domain_from(
            agent_id=agent_id,
            type=event_type,
            data={
                "request_id": event_id,
                "tool": target,
                # ``params`` is the canonical ADR-036 key; ``args`` is the
                # legacy v0.14 shape ``coerce_tool_params`` still tolerates.
                "params": body.args,
                "source": "http.intent_router",
                # The event type loses the ``tool.invoke`` /
                # ``role.invoke`` distinction (both become
                # ``tool.<target>.requested``), so the payload keeps it.
                "type": body.type,
            },
            correlation=correlation,
            # Pin the Event's ``event_id`` to the
            # deterministic hash so the
            # ``correlation_id == event_id`` invariant
            # holds end-to-end (the Event's default
            # would mint a fresh UUID4 and the audit
            # trail would break on the first emit
            # without this pin).
            event_id=UUID(event_id),
            # Gate 1 evaluates the tool's ACL against this principal
            # (``evaluate_acl``); without it every ACL-protected tool
            # denies an externally routed request.
            producer_principal_id=principal.agent_id,
        )
        append_result = await log.append(event)  # type: ignore[union-attr]
        if append_result.is_err():
            logger.error(
                "intent_router.append_failed",
                event_id=event_id,
                error=str(append_result.err_value()),
            )
            raise HTTPException(
                status_code=503,
                detail="EventLog temporarily unavailable",
            )

        return IntentResponse(
            event_id=event_id,
            status="accepted",
            status_url=(f"/agents/{agent_id}/events/{event_id}/status"),
        )


def _get_streaming_response() -> type:
    """
    Lazily import :class:`fastapi.responses.StreamingResponse`.

    The ``fastapi`` package is an optional dependency
    (the ``[api]`` extra). The other ``register_*``
    installers defer the FastAPI imports to the
    FastAPI wrapper module (``_create_app``); SSE
    reuses the same import strategy via this helper.

    The runtime call from ``register_sse_events``
    raises ``ImportError`` with a clear message
    pointing at ``kntgraph[api]`` if FastAPI is
    missing.
    """
    from fastapi.responses import StreamingResponse

    return StreamingResponse


def register_sse_events(
    app: RouterApp,
    FastAPI: type | None = None,
    *,
    Depends: Dependable,
    Principal: type | None = None,
    log: EventLog | None = None,
    auth: PrincipalDep,
) -> None:
    """
    Install ``GET /agents/{agent_id}/events`` — the SSE
    subscribe endpoint (ADR-065 §3.1 / §4.1).

    Behaviour
    ---------

    The endpoint streams the agent's EventLog to the
    client as Server-Sent Events. The client controls
    the start point via ``from=<stream_id>`` (default
    ``"0"`` = replay the whole visible window). The
    server reads new events with a poll-and-yield loop
    while the connection is held. Optional filters
    narrow the stream:

      - ``causation_id=<event_id>`` — only events whose
        ``causation_id`` matches the value (the
        canonical use case: subscribe to the result of
        one POST ``/intents`` request).
      - ``event_class=<domain|lifecycle|tool>`` —
        only events of the given class.

    Each SSE frame carries the canonical payload
    (``event: <type>``, ``id: <stream_id>``,
    ``data: <json>``). The ``id`` is the Redis Stream
    cursor, so the SSE standard ``Last-Event-ID``
    reconnect semantics work out of the box: a client
    that disconnects and reconnects with the last
    ``id`` it received gets the gap replayed.

    A ``:heartbeat\\n\\n`` SSE comment is emitted
    every 15 s when no events have arrived; this
    keeps proxies / load balancers from closing idle
    connections.

    The endpoint REPLACES the long-poll
    ``GET /agents/{agent_id}/events/{event_id}/status``
    (now deprecated). The old endpoint is kept for
    one minor cycle with a ``DeprecationWarning`` at
    request time (ADR-065 §5.1).

    Why poll-and-yield and not real subscribe
    ----------------------------------------

    The EventLog does not yet expose a
    ``subscribe(agent_id)`` primitive (see DEBT
    §2.X for the planned Redis Pub/Sub channel).
    Polling is good enough for v0.14: the poll
    interval is 100 ms (matches the legacy long-poll
    cadence); the EventLog's Redis Stream read is
    cheap; and the SSE framing only adds a few bytes
    per event. When the volume justifies it, the
    internals of this endpoint swap to a real
    Pub/Sub channel without changing the public
    contract.
    """

    StreamingResponse = _get_streaming_response()

    @app.get("/agents/{agent_id}/events")
    async def sse_events(
        agent_id: str,
        principal: Principal = Depends(auth),  # noqa: B008  # type: ignore[valid-type]
        from_: str = "0",
        causation_id: str | None = None,
        event_class: str | None = None,
    ) -> StreamingResponse:  # type: ignore[valid-type]
        """
        Subscribe to the agent's EventLog.

        Query parameters (all optional):
          - ``from_``: the Redis Stream cursor to
            start from (``"0"`` = from the
            beginning). On reconnect, the SSE client
            sends the last ``id`` it received as
            ``Last-Event-ID``; the gateway translates
            that into ``from_``.
          - ``causation_id``: filter to events whose
            ``causation_id`` matches (use the
            ``event_id`` returned by ``POST /intents``
            to subscribe to one specific request).
          - ``event_class``: filter by event class
            (``"domain"``, ``"lifecycle"``, ``"tool"``).
        """
        check_agent_binding(principal, agent_id)

        # The filters are validated once at the entry point;
        # the generator is a pure poll-and-yield loop and
        # trusts its inputs.
        return StreamingResponse(
            sse_event_stream(
                log,  # type: ignore[arg-type]
                agent_id,
                cursor=from_,
                causation_filter=causation_id,
                class_filter=event_class,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )


def register_get_status(
    app: RouterApp,
    FastAPI: type | None = None,
    *,
    Depends: Dependable,
    Principal: type | None = None,
    log: EventLog | None = None,
    auth: PrincipalDep,
) -> None:
    """
    Install ``GET /agents/{agent_id}/events/{event_id}/status``
    (the long-poll status endpoint).

    **Deprecated in v0.14** (ADR-065 §5.1). Use
    ``GET /agents/{agent_id}/events?causation_id=<event_id>``
    (the SSE subscribe endpoint, ``register_sse_events``)
    instead. The endpoint stays in place for one
    minor cycle; emits ``DeprecationWarning`` at
    request time.
    """

    @app.get(
        "/agents/{agent_id}/events/{event_id}/status",
        response_model=StatusResponse,
    )
    async def get_status(
        agent_id: str,
        event_id: str,
        principal: Principal = Depends(auth),  # noqa: B008  # type: ignore[valid-type]
        timeout_s: float = 5.0,
    ) -> StatusResponse:
        """
        Long-poll the EventLog for the terminal
        event with `causation_id == event_id`.

        Polling window: `timeout_s` seconds
        (default 5). Returns `pending` if no
        terminal event arrived in that window;
        the client should poll again.

        **Deprecated:** prefer
        ``GET /agents/{agent_id}/events?causation_id={event_id}``
        (SSE). The new endpoint streams the same
        terminal events without the per-request
        polling overhead; ``Last-Event-ID`` on
        reconnect handles gap replay automatically.
        """
        warnings.warn(
            (
                f"GET /agents/{agent_id}/events/{event_id}/status "
                f"is deprecated; use GET /agents/{agent_id}/events?"
                f"causation_id={event_id} (SSE) instead. See ADR-065 §5.1."
            ),
            DeprecationWarning,
            stacklevel=2,
        )
        check_agent_binding(principal, agent_id)

        def _match(e: Event) -> bool:
            if str(e.causation_id or "") != event_id:
                return False
            return e.event_type.endswith(".completed") or e.event_type.endswith(
                ".failed"
            )

        terminal = await await_terminal_event(
            read=lambda: log.read(agent_id),  # type: ignore[union-attr]
            predicate=_match,
            timeout_s=timeout_s,
            poll_interval_s=DEFAULT_POLL_INTERVAL_S,
        )
        if terminal is None:
            # Deadline reached without a terminal
            # event — the request is still in flight.
            return StatusResponse(
                status="pending",
                event_id=event_id,
            )
        if terminal.event_type.endswith(".completed"):
            return StatusResponse(
                status="completed",
                event_id=event_id,
                result=terminal.data.get("result"),
            )
        # ".failed" — the predicate filters out
        # other event types.
        return StatusResponse(
            status="failed",
            event_id=event_id,
            error=str(terminal.data.get("error", "unknown")),
        )


__all__ = [
    "register_get_status",
    "register_healthz",
    "register_list_tools",
    "register_post_intent",
    "register_sse_events",
]

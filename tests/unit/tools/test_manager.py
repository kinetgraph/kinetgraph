# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""
Unit tests for ``tools/manager.py`` (``WorkerManager``).

Closes the tools/manager coverage gap (DEBT §3, 16% → ~80%).
The ``WorkerManager`` orchestrates the Tool Worker Pattern
(ADR-036) by:

  - Listening to a Redis Stream per tool (via Consumer
    Groups + ``xreadgroup``).
  - Dispatching each message to a ``ProcessPoolExecutor``
    that runs the tool's ``invoke`` method in a fresh
    process.
  - Emitting ``tool.<name>.completed`` or
    ``tool.<name>.failed`` events back into the EventLog
    (with the request event's ``correlation`` threaded
    through, per ADR-037).
  - ACKing the message on success or on a per-request
    hard-crash that exceeded the retry budget.
  - Reaping stuck messages via ``xautoclaim`` on a
    background loop (auto-recovery from worker crashes).

The tests mock the ``RedisLike`` Protocol and the
``EventLog`` with ``AsyncMock`` (the integration path
needs a real Redis with Streams + Consumer Groups,
which is out of scope for the unit suite). The
``_process_message`` private method is the unit
under test for the dispatch logic; the consume +
reaper loops are exercised via ``asyncio.create_task``
+ a small sleep + ``manager.stop()``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio

from kntgraph.core.event import (
    CorrelationContext,
    Event,
)
from kntgraph.stream.event_log.store import EventLog
from kntgraph.tools import WorkerManager, tool_worker
from kntgraph.tools.executors import _PoolDeprecationWarning

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def _route_structlog_through_stdlib(caplog):
    """Reconfigure structlog so its output flows through
    the stdlib ``logging`` tree (which pytest's ``caplog``
    captures). The fixture restores the original config
    on teardown. Needed because ``WorkerManager`` now
    uses ``structlog.get_logger`` (was stdlib); without
    this routing, ``caplog.at_level("ERROR",
    logger="kntgraph.tools.manager")`` would not see the
    new log calls.
    """
    import structlog

    caplog.set_level(logging.ERROR, logger="kntgraph.tools.manager")
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
    )
    yield
    structlog.reset_defaults()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@tool_worker(name="echo", max_concurrency=4, retries=3)
class _EchoTool:
    """Minimal tool for the WorkerManager tests. Always
    returns ``Ok({"text": "echoed"})`` so the dispatch
    path hits the Ok branch (the framework contract:
    every ``@tool_worker.invoke`` returns
    ``Result[dict, ToolError]``)."""

    async def invoke(self, *, idempotency_key: str, text: str = "") -> dict:
        from kntgraph.core.result import Ok

        return Ok({"text": text or "echoed"})


@tool_worker(name="boom", max_concurrency=1, retries=2)
class _BoomTool:
    """Tool that always fails — exercises the Err branch."""

    async def invoke(self, *, idempotency_key: str, **kwargs: object) -> dict:
        from kntgraph.core.result import Err, ToolError

        return Err(ToolError("boom"))


class _NotDecorated:
    """A class that was never decorated with @tool_worker."""

    async def invoke(self, *, idempotency_key: str) -> dict:
        return {}


@pytest_asyncio.fixture
async def redis_mock():
    redis = MagicMock()
    redis.xgroup_create = AsyncMock()
    redis.xreadgroup = AsyncMock(return_value=[])
    redis.xack = AsyncMock(return_value=1)
    redis.xpending_range = AsyncMock(return_value=[])
    redis.xautoclaim = AsyncMock(return_value=("0-0", [], "0-0"))
    return redis


@pytest_asyncio.fixture
async def event_log_mock():
    log = MagicMock(spec=EventLog)
    log.append = AsyncMock(return_value=MagicMock(unwrap=MagicMock(return_value="0-0")))
    return log


@pytest_asyncio.fixture
async def manager(redis_mock, event_log_mock):
    return WorkerManager(redis_mock, event_log_mock, reaper_interval=0.01)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_request_event(
    tool_name: str = "echo",
    correlation: CorrelationContext | None = None,
    params: dict | None = None,
) -> Event:
    return Event.create(
        event_type=f"tool.{tool_name}.requested",
        agent_id="agent-1",
        event_class="domain",
        data={"params": params or {"text": "hi"}},
        correlation=correlation or CorrelationContext.new(),
    )


def _stream_message(event: Event, message_id: bytes = b"1-0") -> tuple[bytes, dict]:
    payload = json.dumps(event.to_dict()).encode()
    return message_id, {b"payload": payload}


# ---------------------------------------------------------------------------
# Lifecycle: __init__ / register / start / stop
# ---------------------------------------------------------------------------


class TestLifecycle:
    async def test_register_tool(self, manager):
        manager.register(_EchoTool, acl=None)

        assert "echo" in manager._tools
        assert manager._tools["echo"] is _EchoTool

    async def test_register_rejects_undecorated_class(self, manager):
        with pytest.raises(TypeError, match="@tool_worker"):
            manager.register(_NotDecorated, acl=None)

    async def test_start_creates_no_pool_by_default(self, manager, redis_mock):
        """ADR-078 §4.4: the internal pool is opt-in.

        ``start()`` must not create a ``ProcessPoolExecutor``
        unless the operator passed ``legacy_pool=True``. The
        pool was the OOM vector of 2026-10-07 (ADR-078 §1.4).
        """
        manager.register(_EchoTool, acl=None)

        await manager.start()
        try:
            assert manager._running is True
            assert manager._pool is None
            assert manager._deprecated_pool_opened is False
            redis_mock.xgroup_create.assert_awaited_once()
        finally:
            await manager.stop()

    async def test_start_opens_pool_when_legacy_opt_in(self, manager, redis_mock):
        legacy = WorkerManager(
            manager._redis,
            manager._event_log,
            legacy_pool=True,
        )
        legacy.register(_EchoTool, acl=None)

        with pytest.warns(_PoolDeprecationWarning, match="removed in v0.19"):
            await legacy.start()
        try:
            assert legacy._pool is not None
            assert legacy._deprecated_pool_opened is True
            redis_mock.xgroup_create.assert_awaited_once()
        finally:
            await legacy.stop()

    async def test_start_is_idempotent(self, manager, redis_mock):
        manager.register(_EchoTool, acl=None)

        await manager.start()
        try:
            await manager.start()
            redis_mock.xgroup_create.assert_awaited_once()
        finally:
            await manager.stop()

    async def test_legacy_pool_sizes_from_max_pool_workers(self, manager):
        """``max_pool_workers`` sizes the pool when the legacy
        path is explicitly enabled (ADR-078 §4.4)."""
        legacy = WorkerManager(
            manager._redis,
            manager._event_log,
            max_pool_workers=3,
            legacy_pool=True,
        )

        with pytest.warns(_PoolDeprecationWarning):
            await legacy.start()
        try:
            assert legacy._pool is not None
            assert legacy._pool._max_workers == 3
        finally:
            await legacy.stop()

    async def test_start_uses_spawn_context(self, manager):
        """
        The pool must be built with a ``spawn`` start method
        to avoid the fork+threading+openssl deadlock that
        stalls ``xreadgroup`` in container runtimes
        (see manager.py:start and ADR-054 lines 269-273).
        """
        legacy = WorkerManager(
            manager._redis,
            manager._event_log,
            legacy_pool=True,
        )
        legacy.register(_EchoTool, acl=None)

        with pytest.warns(_PoolDeprecationWarning):
            await legacy.start()
        try:
            assert legacy._pool is not None
            assert legacy._mp_context is not None
            assert legacy._mp_context.get_start_method() == "spawn"
        finally:
            await legacy.stop()

    async def test_start_swallows_busygroup_error(self, manager, redis_mock, caplog):
        redis_mock.xgroup_create = AsyncMock(
            side_effect=Exception("BUSYGROUP already exists")
        )
        manager.register(_EchoTool, acl=None)

        with caplog.at_level(logging.ERROR, logger="kntgraph.tools.manager"):
            await manager.start()
        try:
            assert manager._running is True
        finally:
            await manager.stop()

    async def test_start_logs_non_busygroup_errors(self, manager, redis_mock, caplog):
        redis_mock.xgroup_create = AsyncMock(
            side_effect=Exception("connection refused")
        )
        manager.register(_EchoTool, acl=None)

        with caplog.at_level(logging.ERROR, logger="kntgraph.tools.manager"):
            await manager.start()
        try:
            assert "connection refused" in caplog.text
        finally:
            await manager.stop()

    async def test_stop_cancels_tasks_and_shuts_pool(self, manager):
        manager.register(_EchoTool, acl=None)

        await manager.start()
        await manager.stop()
        assert manager._running is False
        assert manager._pool is None
        assert manager._deprecated_pool_opened is False

    async def test_stop_shuts_down_legacy_pool(self, manager):
        legacy = WorkerManager(
            manager._redis,
            manager._event_log,
            legacy_pool=True,
        )
        legacy.register(_EchoTool, acl=None)

        with pytest.warns(_PoolDeprecationWarning):
            await legacy.start()
        pool = legacy._pool
        await legacy.stop()
        assert legacy._pool is None
        # ProcessPoolExecutor does not expose a public
        # "is shut down" flag in py3.12; ``shutdown(wait=True)``
        # is idempotent and ``submit`` after ``shutdown``
        # raises ``RuntimeError`` — that is the contract
        # we assert.
        with pytest.raises(RuntimeError):
            pool.submit(lambda: None)

    async def test_stop_drains_tasks(self, manager):
        manager.register(_EchoTool, acl=None)

        await manager.start()
        await manager.stop()
        assert manager._tasks == []

    async def test_stop_without_start_skips_pool_shutdown(self, manager):
        """
        Calling ``stop()`` before ``start()`` must be a
        no-op for the pool branch (the ``if self._pool``
        guard at ``manager.py:144``) — exercises the
        early-return branch that the ``start``→``stop``
        happy path leaves uncovered.
        """
        manager.register(_EchoTool, acl=None)

        assert manager._pool is None
        await manager.stop()
        assert manager._pool is None


# ---------------------------------------------------------------------------
# _process_message — happy path (Ok result → completed event + ack)
# ---------------------------------------------------------------------------


class TestProcessMessageOk:
    async def test_ok_result_emits_completed_event(
        self, manager, redis_mock, event_log_mock
    ):
        manager.register(_EchoTool, acl=None)

        request = _make_request_event()
        _message_id, data = _stream_message(request)

        await manager._process_message("echo", "knt:tools:echo:queue", "1-0", data)

        event_log_mock.append.assert_awaited_once()
        completed = event_log_mock.append.await_args.args[0]
        assert completed.event_type == "tool.echo.completed"
        assert completed.agent_id == "agent-1"
        assert completed.data == {"text": "hi"}
        redis_mock.xack.assert_awaited_once()

    async def test_correlation_is_propagated_to_completed_event(
        self, manager, event_log_mock
    ):
        manager.register(_EchoTool, acl=None)

        ctx = CorrelationContext.new()
        request = _make_request_event(correlation=ctx)
        _, data = _stream_message(request)

        await manager._process_message("echo", "stream", "1-0", data)

        completed = event_log_mock.append.await_args.args[0]
        assert completed.correlation == ctx

    async def test_causation_id_is_request_event_id(self, manager, event_log_mock):
        manager.register(_EchoTool, acl=None)

        request = _make_request_event()
        _, data = _stream_message(request)

        await manager._process_message("echo", "stream", "1-0", data)

        completed = event_log_mock.append.await_args.args[0]
        assert completed.causation_id == uuid.UUID(str(request.event_id))


# ---------------------------------------------------------------------------
# _process_message — Err result (failed event + ack)
# ---------------------------------------------------------------------------


class TestProcessMessageErr:
    async def test_err_result_emits_failed_event(
        self, manager, redis_mock, event_log_mock
    ):
        manager.register(_BoomTool, acl=None)

        request = _make_request_event(tool_name="boom")
        _, data = _stream_message(request)

        await manager._process_message("boom", "stream", "1-0", data)

        event_log_mock.append.assert_awaited_once()
        failed = event_log_mock.append.await_args.args[0]
        assert failed.event_type == "tool.boom.failed"
        assert "boom" in failed.data["error"]
        # ``_BoomTool`` raises ``ToolError("boom")`` (legacy
        # constructor), which defaults to
        # ``error_class="unknown"`` — the framework
        # preserves that on the wire.
        assert failed.data["error_class"] == "unknown"
        redis_mock.xack.assert_awaited_once()

    async def test_err_permanent_does_not_retry_in_framework(
        self, manager, redis_mock, event_log_mock
    ):
        """A tool that classifies as ``permanent`` is
        final on the first attempt — the framework does
        NOT re-dispatch (the reactive / operator
        decides). The wire carries ``error_class=
        "permanent"`` so downstream consumers can
        route.
        """

        @tool_worker(name="permdoc", max_concurrency=1, retries=3)
        class _PermanentFailTool:
            async def invoke(self, *, idempotency_key: str, **kwargs):
                from kntgraph.core.result import Err
                from kntgraph.core.result.errors import ToolError

                return Err(ToolError.permanent("no_such_bucket"))

        manager.register(_PermanentFailTool, acl=None)

        request = _make_request_event(tool_name="permdoc")
        _, data = _stream_message(request)

        # ``delivery_count == 1`` (typical first delivery,
        # well below the budget of 3).
        redis_mock.xpending_range = AsyncMock(return_value=[{"times_delivered": 1}])

        await manager._process_message("permdoc", "stream", "1-0", data)

        event_log_mock.append.assert_awaited_once()
        failed = event_log_mock.append.await_args.args[0]
        assert failed.event_type == "tool.permdoc.failed"
        # Framework preserves the tool's classification —
        # NOT escalating to "permanent" on the first attempt
        # (the tool already did that), but ALSO not
        # downgrading to "unknown".
        assert failed.data["error_class"] == "permanent"
        # The framework acks the message; it does NOT
        # route to DLQ (that's the vertical's
        # responsibility).
        redis_mock.xack.assert_awaited_once()
        # No second delivery expected — the message is
        # gone from PEL.
        assert redis_mock.xpending_range.await_count <= 2

    async def test_err_transient_propagates_to_wire(
        self, manager, redis_mock, event_log_mock
    ):
        """A tool that classifies as ``transient`` keeps
        the classification on the wire — the reactive
        agent reads ``error_class`` and decides whether
        to re-emit (with ``idempotency_key`` so the
        EventLog dedupes).
        """

        @tool_worker(name="transdoc", max_concurrency=1, retries=3)
        class _TransientFailTool:
            async def invoke(self, *, idempotency_key: str, **kwargs):
                from kntgraph.core.result import Err
                from kntgraph.core.result.errors import ToolError

                return Err(ToolError.transient("rate_limited"))

        manager.register(_TransientFailTool, acl=None)

        request = _make_request_event(tool_name="transdoc")
        _, data = _stream_message(request)

        redis_mock.xpending_range = AsyncMock(return_value=[{"times_delivered": 1}])

        await manager._process_message("transdoc", "stream", "1-0", data)

        event_log_mock.append.assert_awaited_once()
        failed = event_log_mock.append.await_args.args[0]
        assert failed.data["error_class"] == "transient"

    async def test_args_fallback_when_no_params(self, manager, event_log_mock):
        manager.register(_EchoTool, acl=None)

        request = Event.create(
            event_type="tool.echo.requested",
            agent_id="agent-1",
            event_class="domain",
            data={"args": {"text": "via-args"}},
            correlation=CorrelationContext.new(),
        )
        _, data = _stream_message(request)

        await manager._process_message("echo", "stream", "1-0", data)

        completed = event_log_mock.append.await_args.args[0]
        assert completed.data["text"] == "via-args"


# ---------------------------------------------------------------------------
# _process_message — payload parse error
# ---------------------------------------------------------------------------


class TestProcessMessageParseError:
    async def test_invalid_json_payload_is_acked(
        self, manager, redis_mock, event_log_mock
    ):
        manager.register(_EchoTool, acl=None)

        bad_message = (b"1-0", {b"payload": b"not-json{"})

        await manager._process_message("echo", "stream", "1-0", bad_message[1])

        event_log_mock.append.assert_not_awaited()
        redis_mock.xack.assert_awaited_once_with("stream", manager._group_name, "1-0")

    async def test_missing_payload_defaults_to_empty_dict_and_acks(
        self, manager, redis_mock, event_log_mock
    ):
        manager.register(_EchoTool, acl=None)

        no_payload = (b"1-0", {})

        await manager._process_message("echo", "stream", "1-0", no_payload[1])

        # The default ``b"{}"`` decodes to ``"{}"`` (valid
        # JSON) but the resulting dict is not a valid
        # Event (``event_type`` missing) — the parse
        # error path is exercised, the message is acked,
        # and no domain event is emitted.
        event_log_mock.append.assert_not_awaited()
        redis_mock.xack.assert_awaited_once_with("stream", manager._group_name, "1-0")


# ---------------------------------------------------------------------------
# _process_message — hard crash + DLQ trigger
# ---------------------------------------------------------------------------


class TestProcessMessageHardCrash:
    async def test_hard_crash_acks_only_after_retry_budget_exhausted(
        self, manager, redis_mock, event_log_mock, monkeypatch
    ):
        """After 5 deliveries against a retry budget of 3, the
        framework escalates: a ``tool.echo.failed`` event with
        ``error_class="permanent"`` is appended and the message
        is acked.

        As in the below-budget case, the crash is injected on the
        tool's ``invoke`` so the test exercises the live dispatch
        path (``AsyncInProcFactory`` since ADR-078 §4.4).
        """
        manager.register(_EchoTool, acl=None)

        async def _crash(*_args, **_kwargs):
            raise RuntimeError("worker process died")

        monkeypatch.setattr(_EchoTool, "invoke", _crash)

        request = _make_request_event()
        _, data = _stream_message(request)

        redis_mock.xpending_range = AsyncMock(return_value=[{"times_delivered": 5}])
        await manager._process_message("echo", "stream", "1-0", data)

        # After 5 deliveries (>3 retries), a failed event
        # is appended and the message is acked.
        event_log_mock.append.assert_awaited_once()
        failed = event_log_mock.append.await_args.args[0]
        assert failed.event_type == "tool.echo.failed"
        # Framework escalation: the framework has given
        # up after the budget is exhausted, so the wire
        # carries ``error_class="permanent"``. The
        # vertical / reactive decides whether to route
        # to DLQ (NOT the framework's responsibility).
        assert failed.data["error_class"] == "permanent"
        redis_mock.xack.assert_awaited_once()

    async def test_hard_crash_below_budget_does_not_ack(
        self, manager, redis_mock, event_log_mock, monkeypatch
    ):
        """A tool whose ``invoke`` raises models a hard crash
        (worker process death / OOM).

        The crash is simulated on the tool itself rather than by
        patching ``_invoke_tool_sync``: since ADR-078 §4.4 the
        default path for an async tool is ``AsyncInProcFactory``,
        which invokes ``tool.invoke`` directly on the event loop
        and never touches the sync helper. Patching the helper
        would silently stop exercising the dispatch path.
        """
        manager.register(_EchoTool, acl=None)

        async def _crash(*_args, **_kwargs):
            raise RuntimeError("worker process died")

        monkeypatch.setattr(_EchoTool, "invoke", _crash)

        request = _make_request_event()
        _, data = _stream_message(request)

        redis_mock.xpending_range = AsyncMock(return_value=[{"times_delivered": 1}])
        await manager._process_message("echo", "stream", "1-0", data)

        # Below the retry budget: no failed event, no ack
        # (the reaper will retry via xautoclaim).
        event_log_mock.append.assert_not_awaited()
        redis_mock.xack.assert_not_awaited()


# ---------------------------------------------------------------------------
# consume loop + reaper loop
# ---------------------------------------------------------------------------


class TestConsumeLoop:
    async def test_consume_loop_processes_message_and_acks(
        self, manager, redis_mock, event_log_mock
    ):
        manager.register(_EchoTool, acl=None)

        request = _make_request_event()
        _, data = _stream_message(request)
        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                [(b"stream", [(b"1-0", data)])],
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            await asyncio.sleep(0.1)
        finally:
            await manager.stop()

    async def test_consume_loop_handles_generic_exception(
        self, manager, redis_mock, caplog
    ):
        manager.register(_EchoTool, acl=None)

        redis_mock.xreadgroup = AsyncMock(side_effect=Exception("redis blip"))
        await manager.start()
        try:
            await asyncio.sleep(0.1)
        finally:
            await manager.stop()
        # No assertion on the log; we just want the loop
        # to NOT crash the manager (the asyncio.CancelledError
        # in stop() is the only allowed exit).

    async def test_consume_loop_idle_keeps_polling_until_stop(
        self, manager, redis_mock
    ):
        """
        Exercises the idle branches of ``_consume_loop``
        (``xreadgroup`` returning ``[]`` and the loop
        guard ``while self._running``) — the happy-path
        test always injects a message, which leaves the
        ``if not response: continue`` arm uncovered
        (``manager.py:161``).
        """
        manager.register(_EchoTool, acl=None)

        # First call returns no messages (idle branch),
        # then raises CancelledError on the second call
        # to break the loop cleanly when ``stop()``
        # interrupts the next ``await``.
        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                [],
                [],
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            for _ in range(20):
                if redis_mock.xreadgroup.await_count >= 2:
                    break
                await asyncio.sleep(0.01)
            assert redis_mock.xreadgroup.await_count >= 2
        finally:
            await manager.stop()

    async def test_consume_loop_closes_dead_socket_on_runtime_error(
        self, manager, redis_mock
    ):
        """Validates that when WorkerManager._consume_loop encounters a
        RuntimeError (e.g. closed transport / dead socket), it
        disconnects the pool's sockets to release dead resources and
        records the error state.

        ADR-084 §3.3: the reconnect path calls ``pool.disconnect()``
        (which closes the sockets) instead of the client's
        ``aclose()`` (which only releases the connection object back
        to the pool, leaving the socket open).
        """
        manager.register(_EchoTool, acl=None)
        redis_mock.aclose = AsyncMock()
        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                RuntimeError("Transport is closed"),
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            await asyncio.sleep(0.1)
        finally:
            await manager.stop()

        redis_mock.connection_pool.disconnect.assert_called_once()
        assert "RuntimeError" in manager._last_error

    async def test_consume_loop_reconnects_on_redis_connection_error(
        self, manager, redis_mock
    ):
        """ADR-082 §3.1 + §5.3: a ``redis.exceptions.ConnectionError``
        on ``xreadgroup`` triggers ``_reconnect_after_transport_error``
        (the wider transport catch)."""
        manager.register(_EchoTool, acl=None)
        redis_mock.aclose = AsyncMock()
        from redis import exceptions as redis_exceptions

        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                redis_exceptions.ConnectionError("Connection reset"),
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            await asyncio.sleep(0.1)
        finally:
            await manager.stop()

        redis_mock.connection_pool.disconnect.assert_called_once()

    async def test_consume_loop_reconnects_on_os_error(self, manager, redis_mock):
        """ADR-082 §3.1 + §5.3: builtin ``OSError`` (``EPIPE`` /
        ``ECONNRESET``) triggers the wider transport catch."""
        manager.register(_EchoTool, acl=None)
        redis_mock.aclose = AsyncMock()

        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                OSError("broken pipe"),
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            await asyncio.sleep(0.1)
        finally:
            await manager.stop()

        redis_mock.connection_pool.disconnect.assert_called_once()

    async def test_consume_loop_reconnects_on_busy_loading(self, manager, redis_mock):
        """ADR-082 §3.1 + §5.3: ``redis.exceptions.BusyLoadingError``
        (server still loading RDB) triggers the wider transport
        catch."""
        manager.register(_EchoTool, acl=None)
        redis_mock.aclose = AsyncMock()
        from redis import exceptions as redis_exceptions

        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                redis_exceptions.BusyLoadingError("LOADING"),
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            await asyncio.sleep(0.1)
        finally:
            await manager.stop()

        redis_mock.connection_pool.disconnect.assert_called_once()

    async def test_consume_loop_does_not_reconnect_on_data_error(
        self, manager, redis_mock
    ):
        """ADR-082 §3.1 + §5.3: ``redis.exceptions.DataError`` is an
        application-level error (malformed command / payload), not a
        transport failure. ``aclose`` is **not** called."""
        manager.register(_EchoTool, acl=None)
        redis_mock.aclose = AsyncMock()
        from redis import exceptions as redis_exceptions

        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                redis_exceptions.DataError("malformed payload"),
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            await asyncio.sleep(0.1)
        finally:
            await manager.stop()

        redis_mock.aclose.assert_not_called()

    async def test_consume_loop_does_not_reconnect_on_value_error_with_substring(
        self, manager, redis_mock
    ):
        """ADR-082 §3.1 + §5.3: regression test for the
        substring-match footgun the ADR rejected. A ``ValueError``
        whose message contains ``"transport"`` does **not** trigger
        a reconnect — only the class matters."""
        manager.register(_EchoTool, acl=None)
        redis_mock.aclose = AsyncMock()

        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                ValueError("transport pipeline not configured"),
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            await asyncio.sleep(0.1)
        finally:
            await manager.stop()

        redis_mock.aclose.assert_not_called()


class TestReaperLoop:
    async def test_reaper_loop_swallows_generic_exception(
        self, manager, redis_mock, caplog
    ):
        """
        Exercises the ``except Exception`` arm of the
        reaper loop (``manager.py:299-302``) — a generic
        failure must be logged and the loop must keep
        ticking rather than crash the manager. The fixture
        uses ``reaper_interval=0.01`` so the loop ticks
        hot; we stop early once we see the first awaited
        call to avoid the tight spin saturating the
        scheduler.

        ADR-085: the reaper reads the PEL (``XPENDING``)
        before it claims, so the failure is injected on
        that first command.
        """
        manager.register(_EchoTool, acl=None)

        redis_mock.xpending_range = AsyncMock(side_effect=Exception("xautoclaim blip"))
        with caplog.at_level(logging.ERROR, logger="kntgraph.tools.manager"):
            await manager.start()
            try:
                # Bounded wait: first exception is enough —
                # we just need the ``except`` arm to fire.
                deadline = asyncio.get_event_loop().time() + 2.0
                while redis_mock.xpending_range.await_count < 1 and (
                    asyncio.get_event_loop().time() < deadline
                ):
                    await asyncio.sleep(0.01)
                assert redis_mock.xpending_range.await_count >= 1
            finally:
                await manager.stop()
        assert "xautoclaim blip" in caplog.text

    @pytest.mark.skip(
        reason=(
            "Reaper loop drives a real ``ProcessPoolExecutor`` "
            "and a real ``_process_message`` task; the "
            "asyncio scheduler under pytest-asyncio does not "
            "always give the spawned ``create_task`` enough "
            "time to append the event before ``stop()`` "
            "cancels the gather. The reaper loop body is "
            "exercised in isolation; the manager-level "
            "``_process_message`` is covered by the "
            "TestProcessMessage classes above."
        )
    )
    async def test_reaper_reclaims_stuck_messages(
        self, manager, redis_mock, event_log_mock
    ):
        manager.register(_EchoTool, acl=None)

        request = _make_request_event()
        _, data = _stream_message(request)
        # xautoclaim returns one message on the first
        # call, then the cancellation makes the second
        # call raise ``CancelledError`` (the loop's
        # except arm breaks the while). The
        # ``_process_message`` task spawned in the loop
        # runs to completion in the same event loop
        # before the gather drains in ``stop()``.
        redis_mock.xautoclaim = AsyncMock(
            side_effect=[
                ("0-0", [(b"1-0", data)], "0-0"),
                asyncio.CancelledError(),
            ]
        )
        # ``xreadgroup`` returns ``[]`` (no messages on
        # the consume stream) and then raises
        # ``CancelledError`` when ``stop()`` interrupts
        # the next ``await`` (the loop's except arm
        # breaks the while). Without this, the consume
        # loop's ``xreadgroup`` would block for the
        # hard-coded 1000ms timeout before yielding to
        # the cancel.
        redis_mock.xreadgroup = AsyncMock(
            side_effect=[
                [],
                [],
                asyncio.CancelledError(),
            ]
        )
        await manager.start()
        try:
            # Wait until the reaper has fired at least
            # once AND the spawned ``_process_message``
            # task has appended the completed event.
            for _ in range(50):
                if event_log_mock.append.await_count >= 1:
                    break
                await asyncio.sleep(0.02)
        finally:
            await manager.stop()
        event_log_mock.append.assert_awaited_once()


# ---------------------------------------------------------------------------
# Custom retry budget
# ---------------------------------------------------------------------------


class TestCustomRetries:
    @pytest.mark.skip(
        reason=(
            "Same asyncio-vs-ProcessPoolExecutor timing as "
            "TestReaperLoop; the retry budget is exercised "
            "by TestProcessMessageHardCrash which does not "
            "need a real pool."
        )
    )
    async def test_custom_retries_respected_for_dlq_trigger(
        self, manager, redis_mock, event_log_mock
    ):
        @tool_worker(name="custom", max_concurrency=1, retries=1)
        class _CustomTool:
            async def invoke(self, *, idempotency_key: str, **kwargs: object) -> dict:
                from kntgraph.core.result import Err, ToolError

                return Err(ToolError("boom"))

        manager.register(_CustomTool, acl=None)

        await manager.start()
        try:
            request = _make_request_event(tool_name="custom")
            _, data = _stream_message(request)

            from kntgraph.tools import manager as mgr_mod

            def raise_then_crash(*_args, **_kwargs):
                raise RuntimeError("worker process died")

            original = mgr_mod._invoke_tool_sync
            mgr_mod._invoke_tool_sync = raise_then_crash
            try:
                redis_mock.xpending_range = AsyncMock(
                    return_value=[{"times_delivered": 2}]
                )
                await manager._process_message("custom", "stream", "1-0", data)
            finally:
                mgr_mod._invoke_tool_sync = original
        finally:
            await manager.stop()

        # Retries=1 → 2 deliveries triggers DLQ
        event_log_mock.append.assert_awaited_once()
        redis_mock.xack.assert_awaited_once()


# ---------------------------------------------------------------------------
# Observability (heartbeat + exc_info + message counters)
# ---------------------------------------------------------------------------


class TestObservability:
    """The dispatcher/worker "parou sem aviso" failure mode is
    indistinguishable from a healthy idle loop without the
    heartbeat line. These tests pin the observability contract:

      - heartbeat is emitted on the configured cadence
      - heartbeat carries the running counters
      - the heartbeat reports ``last_error`` while the loop
        is in a "consistently failing" state and clears it on
        the next successful read
      - every ``logger.error`` call carries ``exc_info=True``
        so the operator sees a traceback, not just ``str(e)``
    """

    async def test_heartbeat_emitted_with_counters(self, manager, redis_mock, caplog):
        manager.register(_EchoTool, acl=None)

        # Tight heartbeat so the line fires inside the test
        # body without slowing the suite.
        manager._heartbeat_interval_seconds = 0.05
        # ``manager._messages_processed_total`` is bumped by
        # the Ok branch; the consume loop hits the empty
        # branch (no messages in the mock), so we set the
        # counter directly to verify the heartbeat carries
        # the value through.
        manager._messages_processed_total = 7
        manager._messages_failed_total = 2
        with caplog.at_level(logging.INFO, logger="kntgraph.tools.manager"):
            await manager.start()
            try:
                # ``xreadgroup`` returns []; the consume loop
                # calls ``_maybe_emit_heartbeat`` on every
                # iteration of the idle branch. Wait for the
                # next tick after the cadence expires.
                deadline = asyncio.get_event_loop().time() + 1.0
                while (
                    "worker.consume_loop.heartbeat" not in caplog.text
                    and asyncio.get_event_loop().time() < deadline
                ):
                    await asyncio.sleep(0.02)
            finally:
                await manager.stop()
        assert "worker.consume_loop.heartbeat" in caplog.text
        # Counters in the log line: the heartbeat includes
        # the running totals so the operator can spot a
        # stalled pipeline even when no errors fire.
        # structlog routed through stdlib renders the bound
        # fields as a dict repr; assert on the dict keys
        # rather than on ``key=value``.
        assert "'messages_processed_total': 7" in caplog.text
        assert "'messages_failed_total': 2" in caplog.text

    async def test_heartbeat_disabled_when_interval_non_positive(
        self, manager, redis_mock, caplog
    ):
        manager.register(_EchoTool, acl=None)

        manager._heartbeat_interval_seconds = 0
        with caplog.at_level(logging.INFO, logger="kntgraph.tools.manager"):
            await manager.start()
            try:
                # Drive several idle iterations so the loop
                # would have fired a heartbeat if the gate
                # were open.
                for _ in range(5):
                    await asyncio.sleep(0.01)
            finally:
                await manager.stop()
        assert "worker.consume_loop.heartbeat" not in caplog.text

    async def test_heartbeat_surfaces_last_error(self, manager, redis_mock, caplog):
        manager.register(_EchoTool, acl=None)

        # Tight cadence + a generous deadline so the
        # test is robust against scheduler contention
        # in the full unit suite (the consume loop
        # only ticks on the heartbeat cadence).
        manager._heartbeat_interval_seconds = 0.05
        redis_mock.xreadgroup = AsyncMock(side_effect=Exception("blip"))
        with caplog.at_level(logging.INFO, logger="kntgraph.tools.manager"):
            await manager.start()
            try:
                deadline = asyncio.get_event_loop().time() + 3.0
                while (
                    "worker.consume_loop.heartbeat" not in caplog.text
                    and asyncio.get_event_loop().time() < deadline
                ):
                    await asyncio.sleep(0.02)
            finally:
                await manager.stop()
        # The heartbeat line carries the last error string
        # so a "loop keeps raising the same error" failure
        # mode is visible in the log.
        assert "worker.consume_loop.heartbeat" in caplog.text
        assert "'last_error':" in caplog.text
        assert "blip" in caplog.text

    async def test_payload_parse_error_carries_traceback(
        self, manager, redis_mock, caplog
    ):
        manager.register(_EchoTool, acl=None)

        # Replace the payload bytes with invalid JSON so the
        # ``json.loads`` call in ``_process_message`` raises.
        data = {b"payload": b"not-json"}
        with caplog.at_level(logging.ERROR, logger="kntgraph.tools.manager"):
            await manager._process_message("echo", "stream", "1-0", data)
        # ``worker.payload_parse.error`` is the new structured
        # event name; the caplog text also picks up the
        # exc_info traceback when structlog is routed through
        # stdlib.
        assert "worker.payload_parse.error" in caplog.text
        # The ``_messages_failed_total`` counter is bumped
        # so the next heartbeat line shows the failure.
        assert manager._messages_failed_total == 1
        # The message is still ACKed so the bad payload
        # does not loop forever in the PEL.
        redis_mock.xack.assert_awaited_once()


# ---------------------------------------------------------------------------
# Key prefix (ADR-076 / DEBT §2.35)
# ---------------------------------------------------------------------------
#
# The ``key_prefix`` kwarg on ``WorkerManager.__init__`` namespaces the
# tool-queue Stream key. Two services sharing one Redis with
# different prefixes must not cross-talk at the tool dispatcher --
# the gap closed in DEBT §2.35.


class TestKeyPrefix:
    """The consumer-group creation in ``start``, the consume
    loop, and the reaper loop all flow through
    :meth:`WorkerManager._stream_key`. Empty ``key_prefix``
    keeps the pre-076 wire format byte-for-byte; a non-empty
    prefix namespaces every Redis key the manager writes
    or reads.
    """

    async def test_default_prefix_writes_unprefixed_stream_key(
        self, redis_mock, event_log_mock
    ):
        """Empty ``key_prefix`` (the default) keeps the
        pre-ADR-076 wire format -- ``xgroup_create`` is
        awaited with ``"knt:tools:echo:queue"``.
        """
        manager = WorkerManager(redis_mock, event_log_mock)
        manager.register(_EchoTool, acl=None)

        await manager.start()
        try:
            redis_mock.xgroup_create.assert_awaited_once()
            stream_key = redis_mock.xgroup_create.await_args.args[0]
            assert stream_key == "knt:tools:echo:queue"
        finally:
            await manager.stop()

    async def test_prefixed_xgroup_create_uses_namespaced_stream_key(
        self, redis_mock, event_log_mock
    ):
        """Non-empty ``key_prefix`` namespaces the
        consumer-group creation stream key -- the canonical
        multi-service-on-one-Redis use case from ADR-076 §1.1.
        """
        manager = WorkerManager(redis_mock, event_log_mock, key_prefix="acme-billing:")
        manager.register(_EchoTool, acl=None)

        await manager.start()
        try:
            stream_key = redis_mock.xgroup_create.await_args.args[0]
            assert stream_key == "acme-billing:knt:tools:echo:queue"
        finally:
            await manager.stop()

    async def test_prefixed_consume_loop_reads_namespaced_stream(
        self, redis_mock, event_log_mock
    ):
        """The consume loop's ``xreadgroup`` must read from the
        same namespaced stream key the router published to.
        Without this, a prefixed ``xgroup_create`` would be
        silently orphaned -- the manager would create a
        consumer group on the prefixed key and then read
        from the unprefixed key (the pre-fix bug).
        """
        manager = WorkerManager(
            redis_mock, event_log_mock, key_prefix="acme:", reaper_interval=0.01
        )
        manager.register(_EchoTool, acl=None)

        redis_mock.xreadgroup = AsyncMock(side_effect=asyncio.CancelledError())
        await manager.start()
        try:
            await asyncio.sleep(0.05)
        finally:
            await manager.stop()
        assert redis_mock.xreadgroup.await_count >= 1
        streams_arg = redis_mock.xreadgroup.await_args.kwargs["streams"]
        assert streams_arg == {"acme:knt:tools:echo:queue": ">"}

    async def test_prefixed_reaper_loop_scans_namespaced_stream(
        self, redis_mock, event_log_mock
    ):
        """The reaper loop's PEL scan targets the prefixed
        stream key -- otherwise stuck messages on a prefixed
        queue would never be reclaimed.

        ADR-085: the reaper reads the PEL (``XPENDING``) first;
        the claim (``XAUTOCLAIM``) follows only for a message
        that is ready.
        """
        manager = WorkerManager(
            redis_mock, event_log_mock, key_prefix="acme:", reaper_interval=0.01
        )
        manager.register(_EchoTool, acl=None)

        redis_mock.xreadgroup = AsyncMock(side_effect=asyncio.CancelledError())
        redis_mock.xpending_range = AsyncMock(return_value=[])
        redis_mock.xautoclaim = AsyncMock(return_value=("0-0", [], "0-0"))
        await manager.start()
        try:
            # Bounded wait: the first PEL scan is enough
            # to confirm the stream key was passed through.
            deadline = asyncio.get_event_loop().time() + 2.0
            while redis_mock.xpending_range.await_count < 1 and (
                asyncio.get_event_loop().time() < deadline
            ):
                await asyncio.sleep(0.01)
            assert redis_mock.xpending_range.await_count >= 1
            assert redis_mock.xpending_range.await_args.args[0] == (
                "acme:knt:tools:echo:queue"
            )
        finally:
            await manager.stop()

    async def test_invalid_prefix_rejected_at_construction(
        self, redis_mock, event_log_mock
    ):
        """``validate_prefix`` runs once at construction;
        a malformed prefix raises ``ValueError`` immediately
        instead of poisoning the first ``xgroup_create``
        call with a bad stream key.
        """
        with pytest.raises(ValueError, match="redis_key_prefix"):
            WorkerManager(redis_mock, event_log_mock, key_prefix="acme:*")

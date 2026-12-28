# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
Integration test: the ``WorkerManager`` runs two tools concurrently.

The invariant is **concurrency**, not latency. A manager that serialises
two tools starts the second only after the first finished, so a fast tool
can be starved behind a slow one. The tools here are **gated**: each
signals that it started and then waits, and the test asserts that both
are in flight before either is allowed to finish. A serialising manager
never starts the second while the first is gated, so the assertion pins
the defect without a clock.

The pair runs several times to catch an intermittent serialisation, and
every request ends with exactly one ``completed`` / ``failed``
resolution.

An earlier version measured the time spent inside each ``invoke`` and
asserted a 200ms budget for the fast tool. That proxy fails under load
without any serialisation happening: the fast tool's own sleep stretches
and the test reports a starvation that does not exist.

It lives under ``tests/integration/`` because it needs a real Redis
(``tests/integration/conftest.py``).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import pytest

from kntgraph.core.event import CorrelationContext, Event
from kntgraph.core.result import Ok, Result, ToolError
from kntgraph.infra.redis._event_log import RedisEventLogAdapter
from kntgraph.stream.event_log import EventLog
from kntgraph.tools import tool_worker
from kntgraph.tools.manager import WorkerManager
from kntgraph.tools.router import ToolRouter

pytestmark = [pytest.mark.asyncio]

#: How many times the slow+fast pair runs, to catch an intermittent
#: serialisation.
_ITERATIONS = 8

#: Deadlock guard, not a timing assertion.
_GUARD_TIMEOUT_S = 10.0


def _resolutions(events: list[Event], request_id: str) -> list[Event]:
    """The events that resolve ``request_id`` (``completed`` / ``failed``)."""
    return [
        event
        for event in events
        if event.event_type.endswith((".completed", ".failed"))
        and str(event.causation_id) == request_id
    ]


async def _await_resolutions(
    log: EventLog,
    agent_id: str,
    request_ids: list[str],
) -> list[Event]:
    """Poll the log until every request has a resolution (guard, not timing)."""
    deadline = time.monotonic() + _GUARD_TIMEOUT_S
    while time.monotonic() < deadline:
        events = await log.read(agent_id)
        if all(_resolutions(events, request_id) for request_id in request_ids):
            return events
        await asyncio.sleep(0.01)
    raise AssertionError("a request was never resolved (guard)")


@tool_worker(name="probe_slow_tool", max_concurrency=4, retries=0)
class SlowTool:
    """Signals that it started, then waits for its gate."""

    started: asyncio.Event
    gate: asyncio.Event

    async def invoke(
        self, *, idempotency_key: str, state: str = "", **kwargs: Any
    ) -> Result[dict, ToolError]:
        type(self).started.set()
        await type(self).gate.wait()
        return Ok({"status": "slow_done"})


@tool_worker(name="probe_fast_tool", max_concurrency=4, retries=0)
class FastTool:
    """Signals that it started, then waits for its gate."""

    started: asyncio.Event
    gate: asyncio.Event

    async def invoke(
        self, *, idempotency_key: str, state: str = "", **kwargs: Any
    ) -> Result[dict, ToolError]:
        type(self).started.set()
        await type(self).gate.wait()
        return Ok({"status": "fast_done"})


async def test_the_manager_runs_two_tools_concurrently(clean_redis: Any) -> None:
    """Both tools are in flight at the same time, and both requests resolve.

    A manager that serialises the pair never starts the second tool while
    the first is gated, so ``asyncio.wait_for`` on the two "started"
    events fails -- which is exactly the starvation this test exists for.
    """
    for iteration in range(_ITERATIONS):
        # Fresh gates per iteration, bound on the classes (not captured by
        # a closure over the loop variables).
        started = {"slow": asyncio.Event(), "fast": asyncio.Event()}
        gates = {"slow": asyncio.Event(), "fast": asyncio.Event()}
        SlowTool.started, SlowTool.gate = started["slow"], gates["slow"]
        FastTool.started, FastTool.gate = started["fast"], gates["fast"]

        log = EventLog(RedisEventLogAdapter(client=clean_redis))
        router = ToolRouter(clean_redis)
        manager = WorkerManager(
            redis=clean_redis,
            event_log=log,
            reaper_interval=5.0,
            reaper_idle_time=15.0,
        )
        manager.register(SlowTool, acl=None)
        manager.register(FastTool, acl=None)

        agent_id = f"probe-{uuid.uuid4()}"
        corr = CorrelationContext.new()
        request_ids: list[str] = []
        for tool_name in ("probe_slow_tool", "probe_fast_tool"):
            request = Event.create(
                event_type=f"tool.{tool_name}.requested",
                agent_id=agent_id,
                event_class="domain",
                data={"params": {"job": tool_name, "iteration": iteration}},
                correlation=corr,
                producer_principal_id="probe",
            )
            await log.append(request)
            await router.route_batch([request])
            request_ids.append(str(request.event_id))

        await manager.start()
        try:
            # Both tools must be in flight before either is allowed to
            # finish.
            await asyncio.wait_for(
                asyncio.gather(started["slow"].wait(), started["fast"].wait()),
                timeout=_GUARD_TIMEOUT_S,
            )
            gates["slow"].set()
            gates["fast"].set()
            events = await _await_resolutions(log, agent_id, request_ids)
        finally:
            # Never leave a gated tool in flight: ``stop`` waits for it.
            gates["slow"].set()
            gates["fast"].set()
            await manager.stop()

        for request_id in request_ids:
            assert len(_resolutions(events, request_id)) == 1, (
                f"iteration {iteration}: {request_id} did not resolve exactly once"
            )

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0

"""
Tests for ``kntgraph.testing.tools`` -- the test-only slow tool.

The tool exists to be observed while it is in flight, so every test here
asserts on the events (``started`` / ``finished``) and on the counter,
never on how long an invocation took. The timeouts are guards: they
bound a hang, they are not the assertion.
"""

from __future__ import annotations

import asyncio

import pytest

from kntgraph.testing.tools import SlowTool, make_slow_tool

# How long a test waits for a state the tool is expected to reach. A guard
# against a hang, never a measurement of the tool's duration.
_GUARD_S = 5.0


@pytest.mark.asyncio
async def test_an_invocation_stays_in_flight_until_the_test_releases_it() -> None:
    """A released invocation resolves; until then it is observably in flight."""
    tool = make_slow_tool(duration_s=30.0)

    task = asyncio.create_task(tool().invoke(idempotency_key="k-1"))
    await asyncio.wait_for(tool.started.wait(), timeout=_GUARD_S)

    assert tool.invocations == 1
    assert not tool.finished.is_set()

    tool.release()
    result = await asyncio.wait_for(task, timeout=_GUARD_S)

    assert result.is_ok()
    assert tool.finished.is_set()


@pytest.mark.asyncio
async def test_an_invocation_ends_on_its_budget_when_nobody_releases_it() -> None:
    """The budget is the ceiling: an invocation nobody releases still ends."""
    tool = make_slow_tool(duration_s=0.2)

    result = await asyncio.wait_for(
        tool().invoke(idempotency_key="k-1"), timeout=_GUARD_S
    )

    assert result.is_ok()
    assert tool.finished.is_set()


@pytest.mark.asyncio
async def test_the_desired_outcome_can_be_a_permanent_failure() -> None:
    """A tool configured to fail returns a permanent ``ToolError``."""
    tool = make_slow_tool(duration_s=0.0, outcome="error")

    result = await asyncio.wait_for(
        tool().invoke(idempotency_key="k-1"), timeout=_GUARD_S
    )

    assert not result.is_ok()
    assert result.err_value_or_raise().error_class == "permanent"


@pytest.mark.asyncio
async def test_an_invocation_accepts_whatever_params_the_dispatch_carries() -> None:
    """The dispatcher forwards the request's params as keyword arguments."""
    tool = make_slow_tool(duration_s=0.0)

    result = await asyncio.wait_for(
        tool().invoke(idempotency_key="k-1", amount=10, nested={"a": 1}),
        timeout=_GUARD_S,
    )

    assert result.is_ok()


@pytest.mark.asyncio
async def test_a_minted_tool_shares_no_state_with_another() -> None:
    """Two tools from the factory observe each other neither in state nor count."""
    first = make_slow_tool(name="slow_first", duration_s=0.0)
    second = make_slow_tool(name="slow_second", duration_s=0.0)

    await asyncio.wait_for(first().invoke(idempotency_key="k-1"), timeout=_GUARD_S)

    assert first.invocations == 1
    assert second.invocations == 0
    assert first.started.is_set()
    assert not second.started.is_set()
    assert first.name != second.name


@pytest.mark.asyncio
async def test_configuring_the_shared_class_resets_what_earlier_tests_left() -> None:
    """``configure`` on the base class starts from a clean slate."""
    SlowTool.configure(duration_s=0.0)
    await asyncio.wait_for(SlowTool().invoke(idempotency_key="k-1"), timeout=_GUARD_S)
    assert SlowTool.invocations == 1

    SlowTool.configure(duration_s=0.0)

    assert SlowTool.invocations == 0
    assert not SlowTool.started.is_set()
    assert not SlowTool.released.is_set()
    assert not SlowTool.finished.is_set()

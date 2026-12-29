# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0

"""
testing.tools -- tools that exist only to make tests deterministic.

Every deadline test needs a request that is still in flight when the
deadline fires, and it needs to decide when that request ends. A real
slow dependency gives neither: it takes as long as it takes, and the
test cannot shorten it. ``SlowTool`` is the substitute -- it stays in
flight until the test releases it or its budget runs out, and it reports
when it started and when it finished.

The desired state lives on the **class**, not in the constructor: the
framework instantiates a tool itself, with no arguments
(``tools/executors.py``, ``tools/_worker_invocation.py``), so a
constructor that requires arguments would break the production path.
``make_slow_tool`` mints a fresh subclass per test, which is how a test
gets its own state without resetting a shared class.

The tool declares ``async def invoke``, so it runs on the Manager's
event loop under ``AsyncInProcFactory``. Class state does not cross a
``spawn`` boundary: a slow tool that has to run under
``ProcessPoolFactory`` would need its state in ``tool_params`` instead.
"""

from __future__ import annotations

import asyncio
from typing import Literal

from ..core._typing import JsonValue
from ..core.result import Err, Ok, Result, ToolError
from ..tools import tool_worker

__all__ = ["SlowOutcome", "SlowTool", "make_slow_tool"]

# What an invocation returns once the wait ends: a success or a permanent
# failure. "Never resolves" is not an outcome -- an invocation nobody
# releases ends on its budget like any other.
SlowOutcome = Literal["ok", "error"]

# The budget of an invocation nobody releases. Long enough that a test
# which forgets to release still observes the deadline it is testing,
# short enough that a leaked invocation does not outlive the suite.
DEFAULT_DURATION_S = 30.0

# One iteration of the wait loop. The loop wakes this often to notice a
# release, so a test that releases an in-flight invocation waits at most
# one slice for it to end.
_SLICE_S = 0.05


@tool_worker(name="slow_tool", max_concurrency=1, retries=0)
class SlowTool:
    """A tool that stays in flight until released or until its budget ends."""

    # How long an invocation may stay in flight when no test releases it.
    duration_s: float = DEFAULT_DURATION_S

    # What the invocation returns once the wait ends.
    outcome: SlowOutcome = "ok"

    # Set the moment an invocation enters flight.
    started: asyncio.Event = asyncio.Event()

    # Set by ``release``; ends the wait of every in-flight invocation.
    released: asyncio.Event = asyncio.Event()

    # Set the moment an invocation leaves flight, whatever its outcome.
    finished: asyncio.Event = asyncio.Event()

    # How many invocations entered flight since the last ``configure``.
    invocations: int = 0

    @classmethod
    def configure(
        cls,
        *,
        duration_s: float = DEFAULT_DURATION_S,
        outcome: SlowOutcome = "ok",
    ) -> type[SlowTool]:
        """Set this class's desired state and return the class.

        Fresh events and a zeroed counter come with the state, so a test
        that configures the tool never observes an earlier test's
        invocation.
        """
        cls.duration_s = duration_s
        cls.outcome = outcome
        cls.started = asyncio.Event()
        cls.released = asyncio.Event()
        cls.finished = asyncio.Event()
        cls.invocations = 0
        return cls

    @classmethod
    def release(cls) -> None:
        """Let every in-flight invocation finish now.

        The wait loop notices within one slice, so a test can assert on
        the resolution right after calling this.
        """
        cls.released.set()

    async def invoke(
        self, *, idempotency_key: str, **params: object
    ) -> Result[dict[str, JsonValue], ToolError]:
        """Stay in flight until the test releases the tool or the budget ends.

        ``params`` accepts whatever the dispatch carries: a test tool has
        no inputs of its own, and the dispatcher forwards the request's
        params as keyword arguments. The annotation is ``object`` because
        ``JsonValue`` makes the decorator's schema builder recurse without
        end.
        """
        del idempotency_key, params
        cls = type(self)
        cls.invocations += 1
        cls.started.set()
        loop = asyncio.get_running_loop()
        budget_end = loop.time() + cls.duration_s
        while not cls.released.is_set() and loop.time() < budget_end:
            await asyncio.sleep(_SLICE_S)
        cls.finished.set()
        if cls.outcome == "error":
            return Err(
                ToolError("slow_tool failed on purpose", error_class="permanent")
            )
        return Ok({"status": "slow_done", "invocations": cls.invocations})


def make_slow_tool(
    *,
    name: str = "slow_tool",
    duration_s: float = DEFAULT_DURATION_S,
    outcome: SlowOutcome = "ok",
    max_concurrency: int = 1,
) -> type[SlowTool]:
    """A ``SlowTool`` subclass of its own, already configured.

    Each call returns a class with its own events, counter and desired
    state, so two tests -- or two tools in one manager -- never observe
    each other. ``name`` is the tool name the manager registers; two
    tools in the same manager need two names.
    """
    minted = type(
        f"SlowTool_{name}",
        (SlowTool,),
        {"__module__": __name__, "__doc__": SlowTool.__doc__},
    )
    tool_worker(name=name, max_concurrency=max_concurrency, retries=0)(minted)
    return minted.configure(duration_s=duration_s, outcome=outcome)

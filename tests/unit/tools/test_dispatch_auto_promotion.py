# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0

"""
The auto-promotion warning belongs to the dispatch decision (ADR-078 §7.4).

``AsyncInProcFactory`` warned from inside ``__call__``, so a host that
registered the factory explicitly -- pinning exactly the strategy the
warning asks for -- still got the warning on its first invocation. The
warning now fires where the decision is made: the default branch of
``dispatch_to_tool``, and only there.

These tests drive the real decision tree, with no Manager: the branch a
tool takes is a function of the ``executors`` mapping alone.
"""

from __future__ import annotations

import asyncio
import warnings
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from kntgraph.core.result import Ok, Result
from kntgraph.tools import _default_dispatch
from kntgraph.tools._dispatch import dispatch_to_tool
from kntgraph.tools.executors import (
    AsyncInProcFactory,
    ProcessPoolFactory,
    _PoolDeprecationWarning,
)


class AsyncEcho:
    """An async tool -- the shape the default branch auto-promotes."""

    async def invoke(
        self, *, idempotency_key: str
    ) -> Result[dict[str, Any], Exception]:
        return Ok({"echo": idempotency_key})


class OtherAsyncEcho(AsyncEcho):
    """A second tool class, so the dedup key is exercised."""


class SyncEcho:
    """A sync tool -- the shape that needs a caller-owned pool."""

    def invoke(self, *, idempotency_key: str) -> Result[dict[str, Any], Exception]:
        return Ok({"echo": idempotency_key})


def _dispatch(tool_cls: type, *, executors: dict[str, Any]) -> None:
    """One dispatch through the real decision tree."""
    asyncio.run(
        dispatch_to_tool(
            tool_cls.__name__,
            tool_cls,
            "k-1",
            {},
            executors=executors,
            pool=None,
        )
    )


def _pool_warnings(
    caught: list[warnings.WarningMessage],
) -> list[warnings.WarningMessage]:
    """The ``_PoolDeprecationWarning``s among the recorded warnings."""
    return [w for w in caught if issubclass(w.category, _PoolDeprecationWarning)]


def test_the_default_branch_warns_once_per_tool() -> None:
    """An undeclared async tool warns once, however many messages it serves."""
    _default_dispatch._WARNED_AUTO_PROMOTION.discard(AsyncEcho)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _dispatch(AsyncEcho, executors={})
        _dispatch(AsyncEcho, executors={})

    assert len(_pool_warnings(caught)) == 1


def test_two_distinct_tools_each_warn_once() -> None:
    """The dedup is keyed by tool class, not by the process alone."""
    _default_dispatch._WARNED_AUTO_PROMOTION.discard(AsyncEcho)
    _default_dispatch._WARNED_AUTO_PROMOTION.discard(OtherAsyncEcho)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for tool_cls in (AsyncEcho, OtherAsyncEcho, AsyncEcho):
            _dispatch(tool_cls, executors={})

    assert len(_pool_warnings(caught)) == 2


def test_an_explicitly_registered_in_proc_factory_never_warns() -> None:
    """A host that pinned the strategy the warning asks for stays silent."""
    _default_dispatch._WARNED_AUTO_PROMOTION.discard(AsyncEcho)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        _dispatch(AsyncEcho, executors={AsyncEcho.__name__: AsyncInProcFactory()})

    assert _pool_warnings(caught) == []


def test_an_explicitly_registered_process_pool_factory_never_warns() -> None:
    """The same holds for the other built-in factory."""
    _default_dispatch._WARNED_AUTO_PROMOTION.discard(SyncEcho)
    pool = ThreadPoolExecutor(max_workers=1)

    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _dispatch(
                SyncEcho,
                executors={SyncEcho.__name__: ProcessPoolFactory(pool, concurrency=1)},
            )
    finally:
        pool.shutdown()

    assert _pool_warnings(caught) == []

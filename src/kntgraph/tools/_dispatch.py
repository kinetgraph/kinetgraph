# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
Pure dispatch for ``WorkerManager`` (ADR-069, ADR-078).

``dispatch_to_tool`` routes one tool message to a runner through two
branches: the ``executor_factory`` the host registered for the tool, or
the default pick (``_default_dispatch``). A registered factory lets a
caller route heavy tools (ML models, sidecars, GPU pins) to dedicated
pools without forking the framework.

The function is pure in its decisions: it reads the ``executors`` and
``pool`` parameters and writes its return value. ACL, observability and
Redis XACK stay on the Manager side.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import ProcessPoolExecutor
from typing import cast

from kntgraph.core._typing import JsonValue
from kntgraph.tools._result import ToolResult
from kntgraph.tools._worker_invocation import _invoke_tool_sync

# ADR-069: the dispatch factory protocol. The signature is
# ``(sync_invoke_fn, idempotency_key, tool_params) -> awaitable[ToolResult]``
# — the factory receives the sync ``_invoke_tool_sync`` (so it
# can offload to its own pool) and the params dict, and returns
# an awaitable that resolves to a ``ToolResult`` (the
# discriminated-union replacement for the legacy
# ``result_dict``).
type ToolSyncInvoke = Callable[
    [type, str, "Mapping[str, JsonValue]"],
    ToolResult,
]
ExecutorFactory = Callable[
    [ToolSyncInvoke, str, "Mapping[str, JsonValue]"],
    Awaitable[ToolResult],
]


async def dispatch_to_tool(
    tool_name: str,
    tool_cls: type,
    idempotency_key: str,
    tool_params: Mapping[str, JsonValue],
    *,
    executors: Mapping[str, ExecutorFactory],
    pool: ProcessPoolExecutor | None,
) -> ToolResult:
    """The dispatch decision tree (ADR-078).

    Two branches: the per-tool ``executor_factory`` registered at
    ``register(executor_factory=...)``, else the default pick --
    ``AsyncInProcFactory`` for async tools, ``ProcessPoolFactory``
    (caller-owned pool) for sync / cpu-bound ones.

    ``pool`` is the Manager's deprecated internal executor, present only
    under ``legacy_pool=True``. ACL, observability and Redis XACK stay on
    the Manager side.
    """
    # 1. Per-tool ``executor_factory`` override (preferred).
    factory: ExecutorFactory | None = executors.get(tool_name)
    if factory is not None:
        return await factory(
            _invoke_tool_sync,
            idempotency_key,
            _params_for_factory(factory, tool_cls, tool_params),
        )

    # 2. Default pick. Imported here because ``_default_dispatch``
    # imports this module for ``_params_for_factory``.
    from kntgraph.tools._default_dispatch import dispatch_with_default_factory

    return await dispatch_with_default_factory(
        tool_cls, idempotency_key, tool_params, pool=pool
    )


def _params_for_factory(
    factory: ExecutorFactory,
    tool_cls: type,
    tool_params: Mapping[str, JsonValue],
) -> Mapping[str, JsonValue]:
    """Attach ``__tool_cls__`` for built-in factories that read the
    target class from ``tool_params``; leave custom factories with
    the clean caller-supplied params."""
    from kntgraph.tools.executors import AsyncInProcFactory, ProcessPoolFactory

    if isinstance(factory, (AsyncInProcFactory, ProcessPoolFactory)):
        return {
            **dict(tool_params),
            "__tool_cls__": cast(type, tool_cls),  # type: ignore[arg-type]
        }
    return tool_params


__all__ = ["ExecutorFactory", "ToolSyncInvoke", "dispatch_to_tool"]

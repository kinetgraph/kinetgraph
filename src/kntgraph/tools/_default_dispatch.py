# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0

"""
tools._default_dispatch -- the default branch of the tool dispatch (ADR-078 §7.4).

``dispatch_to_tool`` has two branches: a factory the host registered for
the tool, and the default pick. This module owns the second one, because
it is the only place that knows the tool was **auto-promoted** -- it
reached ``AsyncInProcFactory`` without declaring it.

The warning lives here rather than in the factory: a host that
registered the factory explicitly took the first branch, so registering
the strategy the warning asks for is not itself a warning.

The dedup is module-level and keyed by tool class (ADR-078 §7.4): the
default path builds a fresh factory per dispatch, so an instance-scoped
dedup warned on every message.
"""

from __future__ import annotations

import warnings
from concurrent.futures import ProcessPoolExecutor
from typing import TYPE_CHECKING

from kntgraph.tools._dispatch import _params_for_factory
from kntgraph.tools._worker_invocation import _invoke_tool_sync
from kntgraph.tools.executors import (
    AsyncInProcFactory,
    _PoolDeprecationWarning,
    default_factory_for,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from kntgraph.core._typing import JsonValue
    from kntgraph.tools._result import ToolResult

__all__ = ["dispatch_with_default_factory", "warn_auto_promoted_once"]

# The tool classes this process already warned about.
_WARNED_AUTO_PROMOTION: set[type] = set()


def warn_auto_promoted_once(tool_cls: type) -> None:
    """Warn once per tool class that it reached the in-proc factory undeclared."""
    if tool_cls in _WARNED_AUTO_PROMOTION:
        return
    _WARNED_AUTO_PROMOTION.add(tool_cls)
    warnings.warn(
        (
            "Tool uses AsyncInProcFactory by default; "
            "register executor_factory= explicitly to "
            "pin the strategy (ADR-078)."
        ),
        _PoolDeprecationWarning,
        stacklevel=3,
    )


async def dispatch_with_default_factory(
    tool_cls: type,
    idempotency_key: str,
    tool_params: Mapping[str, JsonValue],
    *,
    pool: ProcessPoolExecutor | None = None,
) -> ToolResult:
    """Dispatch ``tool_cls`` through the factory the framework picks for it.

    The in-proc pick is the auto-promotion, and it warns once per tool
    class. ``pool`` is the Manager's deprecated internal executor, handed
    to ``default_factory_for`` for a sync tool.
    """
    factory = default_factory_for(tool_cls, pool=pool)
    if isinstance(factory, AsyncInProcFactory):
        warn_auto_promoted_once(tool_cls)
    return await factory(
        _invoke_tool_sync,
        idempotency_key,
        _params_for_factory(factory, tool_cls, tool_params),
    )

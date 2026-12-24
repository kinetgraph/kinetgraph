# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""concordos.saga._gate2 -- Gate 2 tool authorisation helper for Sagas.

Centralises the ADR-060 §3.0 ``RoleComponent.allowed_tools`` check for
both forward step dispatch and compensation rollback so neither path
duplicates branching or emits a ``tool.<name>.requested`` event when
the agent's persona forbids the tool.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from kntgraph.core.components.role import RoleComponent, has_tool_access
from kntgraph.tools.system import build_tool_request_event

from ._records import _SagaSystemLike, emit

if TYPE_CHECKING:
    from kntgraph.concordos.base import ViewTrigger
    from kntgraph.core._typing import JsonValue
    from kntgraph.core.event.event import Event
    from kntgraph.core.world.view import AgentView

__all__ = ["emit_tool_or_gate2_denied"]


def emit_tool_or_gate2_denied(
    saga: _SagaSystemLike,
    view: AgentView,
    tool_name: str,
    params: Mapping[str, JsonValue],
    trigger: ViewTrigger,
) -> Event:
    """Emit ``tool.<name>.requested`` or a Gate 2 ``tool.<name>.failed`` event.

    When ``view`` carries a ``RoleComponent`` whose ``allowed_tools``
    does not admit ``tool_name``, emits ``tool.<name>.failed`` with
    ``error="permission_denied"`` instead of requesting the tool.
    """
    role = view.components.get(RoleComponent)
    if not has_tool_access(role, tool_name):
        payload: dict[str, JsonValue] = {
            "saga_id": params.get("saga_id", ""),
            "tool_name": tool_name,
            "error": "permission_denied",
            "source": "saga_gate2",
        }
        if "compensating_step" in params:
            payload["compensating_step"] = params["compensating_step"]
        return emit(
            saga,
            trigger,
            event_type=f"tool.{tool_name}.failed",
            data=payload,
        )
    return build_tool_request_event(
        agent_id=trigger.agent_id,
        tool_name=tool_name,
        params=params,
        causation_id=trigger.event_id,
        correlation=trigger.correlation,
    )

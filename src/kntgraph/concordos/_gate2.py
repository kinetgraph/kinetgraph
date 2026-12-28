# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""concordos._gate2 -- Gate 2 tool authorisation for the Concordos (ADR-060 §3.0).

Both Concordos request tools on the agent's behalf: a saga step
(forward and compensation) and an FSM ``on_entry`` target. Gate 2 is
the same check for both -- the tool must be in the agent's
``RoleComponent.allowed_tools`` -- so the check and the denial event
live here once, and each caller names its ``source``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from kntgraph.core.components.role import RoleComponent, has_tool_access
from kntgraph.tools.system import build_tool_request_event

if TYPE_CHECKING:
    from kntgraph.concordos.base import ViewTrigger
    from kntgraph.core._typing import JsonValue
    from kntgraph.core.event.event import Event
    from kntgraph.core.world.view import AgentView

__all__ = ["emit_tool_or_gate2_denied"]

#: The ``params`` keys a denial event carries over as context, so an
#: operator can tell which saga step or FSM state was denied. Keys
#: absent from ``params`` are omitted.
_DENIAL_CONTEXT_KEYS = ("saga_id", "compensating_step", "state")


def emit_tool_or_gate2_denied(
    view: AgentView,
    tool_name: str,
    params: Mapping[str, JsonValue],
    trigger: ViewTrigger,
    *,
    source: str,
) -> Event:
    """Emit ``tool.<name>.requested`` or a Gate 2 ``tool.<name>.failed`` event.

    When ``view`` carries a ``RoleComponent`` whose ``allowed_tools``
    does not admit ``tool_name``, emits ``tool.<name>.failed`` with
    ``error="permission_denied"`` instead of requesting the tool. A
    view with no role installed is permissive, the framework's legacy
    behaviour (``has_tool_access``).

    Args:
        view: The agent's view; the role policy is read from it.
        tool_name: The tool the Concordo wants to request.
        params: The request payload; the denial carries its context keys.
        trigger: The trigger the emission is caused by.
        source: The emitting Concordo (``"saga_gate2"``, ``"fsm_gate2"``).
    """
    role = view.components.get(RoleComponent)
    if not has_tool_access(role, tool_name):
        from kntgraph.core.event.event import Event

        payload: dict[str, JsonValue] = {
            "tool_name": tool_name,
            "error": "permission_denied",
            "source": source,
        }
        for key in _DENIAL_CONTEXT_KEYS:
            if key in params:
                payload[key] = params[key]
        return Event.create(
            agent_id=trigger.agent_id,
            event_type=f"tool.{tool_name}.failed",
            event_class="domain",
            data=payload,
            causation_id=trigger.event_id,
            correlation=trigger.correlation,
        )
    return build_tool_request_event(
        agent_id=trigger.agent_id,
        tool_name=tool_name,
        params=params,
        causation_id=trigger.event_id,
        correlation=trigger.correlation,
    )

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""concordos.saga._trigger -- the saga's declared entry point (ADR-073 §4.5).

A saga may declare ``trigger_event``: the event that starts it. This
module turns that declaration into the ``saga.<name>.started`` event the
fold projection and ``SagaSystem`` already consume, with an id derived
from the trigger so a re-fold cannot start a second instance
(ADR-069 §7.1), and with ``definition_version`` pinned at the start
(ADR-092 §2.2).

``build_view_trigger`` lives here too: ``SagaSystem`` and the trigger
system read the same trigger surface from the view, so the two cannot
disagree about what the agent's latest domain event is.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar
from uuid import UUID

from kntgraph.core.event.correlation import correlation_middleware
from kntgraph.core.event.id_helpers import generate_deterministic_event_id

from ..base import ViewTrigger
from ._components import SagaProgressComponent
from ._config import SagaConfig
from ._versioning import has_active_trigger

if TYPE_CHECKING:
    from kntgraph.core._typing import JsonValue
    from kntgraph.core.event.event import Event
    from kntgraph.core.world.view import AgentView
    from kntgraph.core.world.world import World

__all__ = ["SagaTriggerSystem", "build_view_trigger"]

#: ADR-074 cursor key: the dispatcher advances it after the system ran.
_CURSOR_KEY = "SagaTriggerSystem"

#: The directions in which a saga instance still occupies the agent's
#: single ``SagaProgressComponent``; a trigger arriving in one of them
#: starts nothing (ADR-069 §7.1 keeps concurrency undefined).
_IN_FLIGHT_DIRECTIONS = frozenset({"forward", "compensating"})


def build_view_trigger(view: AgentView) -> ViewTrigger | None:
    """The view's latest domain event as a ``ViewTrigger``.

    ``None`` when the agent has no domain event yet (ADR-069 §11.16).
    """
    trigger_type = view.domain_phase
    if trigger_type is None:
        return None
    return ViewTrigger(
        agent_id=view.agent_id,
        event_type=trigger_type,
        event_id=UUID(str(view.last_event_id))
        if view.last_event_id is not None
        else None,
        data=view.components.get(trigger_type, {}),
        correlation=correlation_middleware.current(),
    )


class SagaTriggerSystem:
    """Starts a saga when its declared ``trigger_event`` arrives.

    Pure: the same ``World`` yields the same ``list[Event]``. The
    ``started`` event carries the trigger's payload as the saga's
    initial params, a ``saga_id`` derived from the trigger event, and
    the config's ``definition_version``.

    The scan is over every agent view: the framework has no index by
    ``domain_phase``, and an agent that has not started the saga yet
    carries no ``SagaProgressComponent`` to query by. The per-system
    cursor (ADR-074) keeps an already-seen trigger from re-firing.
    """

    __slots__ = ("_config",)
    __cursor_key__: ClassVar[str] = _CURSOR_KEY

    def __init__(self, config: SagaConfig) -> None:
        self._config = config

    def __call__(self, world: World) -> list[Event]:
        if not has_active_trigger(self._config):
            return []
        trigger_event = self._config.trigger_event
        out: list[Event] = []
        for view in world.views.values():
            if view.domain_phase != trigger_event:
                continue
            if view.cursors.get(_CURSOR_KEY) == view.last_event_id:
                continue
            if self._instance_in_flight(view):
                continue
            trigger = build_view_trigger(view)
            if trigger is None:
                continue
            out.append(self._started(trigger))
        return out

    def _instance_in_flight(self, view: AgentView) -> bool:
        """True when this saga already runs on the agent."""
        progress = view.get_component(SagaProgressComponent)
        if progress is None or progress.saga_name != self._config.name:
            return False
        return progress.direction in _IN_FLIGHT_DIRECTIONS

    def _started(self, trigger: ViewTrigger) -> Event:
        """Build the ``saga.<name>.started`` event for ``trigger``."""
        from kntgraph.core.event.event import Event

        event_type = f"saga.{self._config.name}.started"
        data: dict[str, JsonValue] = {
            **(dict(trigger.data) if isinstance(trigger.data, Mapping) else {}),
            "saga_id": str(trigger.event_id),
            "definition_version": self._config.version,
        }
        event_id = generate_deterministic_event_id(
            causation_id=trigger.event_id or "root",
            event_type=event_type,
            data=data,
            agent_id=trigger.agent_id,
        )
        return Event.create(
            event_id=event_id,
            agent_id=trigger.agent_id,
            event_type=event_type,
            event_class="domain",
            data=data,
            causation_id=trigger.event_id,
            correlation=trigger.correlation,
        )

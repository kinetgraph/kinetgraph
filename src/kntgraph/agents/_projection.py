# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""agents._projection -- materialise ``RoleComponent`` from the event stream.

ADR-088 §2.6: the framework has no projection that materialises
``RoleComponent``; each vertical invents its own. This is the
framework's member of the projection family, alongside
``FSMProjection`` and ``SagaProjection``.

The role event payload
----------------------
The definition names the event *type*; the schema is the vertical's
(ADR-088 §3.7). Two keys are read:

``persona``
    The runtime-assigned persona. Falls back to ``RoleSpec.persona``.
``instructions``
    The persona instructions. Defaults to the empty string.

The capability policy is **never** read from the event. It comes
from ``RoleSpec.allowed_tools``: dropping it would silently disable
gate 2, because ``has_tool_access`` is permissive when no role is
installed.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from kntgraph.core.components.role import RoleComponent
from kntgraph.core.world import World

if TYPE_CHECKING:
    from kntgraph.agents._definition import RoleSpec
    from kntgraph.core.event import Event


class RoleProjection:
    """Materialise ``RoleComponent`` from the role event stream.

    The spec supplies the capability policy; the event supplies the
    persona and instructions the runtime assigned.

    Pure: the same ``(world, events)`` yields the same ``World``. The
    dispatcher replays ticks during recovery, and a projection that is
    not pure breaks replay.

    Attributes:
        spec: The declared persona and capability policy.
        event_type: The role event type this projection listens to.
        agent_id: Optional target agent identifier. When set, events
            for other agents are ignored so multiple agents can share
            one dispatcher without overwriting each other's policy.
        match_persona: When ``True``, only events whose payload
            ``persona`` matches ``spec.persona`` are projected.
    """

    __slots__ = ("_agent_id", "_event_type", "_match_persona", "_spec")

    def __init__(
        self,
        spec: RoleSpec,
        event_type: str,
        *,
        agent_id: str | None = None,
        match_persona: bool = False,
    ) -> None:
        self._spec = spec
        self._event_type = event_type
        self._agent_id = agent_id
        self._match_persona = match_persona

    @property
    def spec(self) -> RoleSpec:
        """The declared persona and capability policy."""
        return self._spec

    @property
    def event_type(self) -> str:
        """The role event type this projection listens to."""
        return self._event_type

    @property
    def agent_id(self) -> str | None:
        """Optional agent identifier scoping this projection."""
        return self._agent_id

    @property
    def match_persona(self) -> bool:
        """Whether events must match ``spec.persona`` to be projected."""
        return self._match_persona

    def _matches(self, event: Event) -> bool:
        """Return ``True`` when ``event`` is in scope for this projection."""
        if event.event_type != self._event_type:
            return False
        if self._agent_id is not None and event.agent_id != self._agent_id:
            return False
        return not (
            self._match_persona and event.data.get("persona") != self._spec.persona
        )

    def __call__(self, world: World, events: list[Event]) -> World:
        """Project the role events of this batch onto their agents.

        Args:
            world: The post-base-fold world.
            events: The batch of new events.

        Returns:
            A new world with the role component materialised, or the
            same world when the batch carries no role event.
        """
        role_events = [event for event in events if self._matches(event)]
        if not role_events:
            return world

        new_views = dict(world.views)
        changed = False
        for event in role_events:
            view = new_views.get(event.agent_id)
            if view is None:
                # The base fold did not create a view for this agent.
                continue
            components = dict(view.components)
            components[RoleComponent] = self._component_from(event)
            projected = replace(view, components=components)
            if projected is view:
                continue
            new_views[event.agent_id] = projected
            changed = True

        if not changed:
            return world

        storage = world.storage
        for agent_id, view in new_views.items():
            if world.views.get(agent_id) is view:
                continue
            storage = storage.clone_with_entity(agent_id, dict(view.components))
        return World(tick=world.tick, storage=storage, views=new_views)

    def _component_from(self, event: Event) -> RoleComponent:
        """Build the component the role event describes.

        The policy always comes from the spec; the event only
        contributes the runtime-assigned persona and instructions.
        """
        data = event.data
        persona = data.get("persona")
        instructions = data.get("instructions")
        return self._spec.to_component(
            instructions=instructions if isinstance(instructions, str) else "",
            persona=persona if isinstance(persona, str) and persona else None,
        )


__all__ = ["RoleProjection"]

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

Seeding -- gate 2 is closed by default
--------------------------------------
``has_tool_access(None, tool)`` returns ``True``, so an agent whose
role event has not arrived yet may request any tool. An
instance-scoped projection therefore **seeds** the declared policy
onto every in-scope view that carries no ``RoleComponent``: the
persona is the declared one and the instructions are empty until a
role event overrides them. A role event always wins over the seed.

A persona archetype (``match_persona=True`` with no instance scope)
cannot seed. The runtime persona is what decides whether the
projection applies, and it exists only in the event. Such a
projection activates on the role event, and the window before it is
the documented residual of the permissive default.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import replace
from typing import TYPE_CHECKING

from kntgraph.core.components.role import RoleComponent
from kntgraph.core.world import World

if TYPE_CHECKING:
    from kntgraph.agents._definition import RoleSpec
    from kntgraph.core.event import Event


def _instance_scope(
    agent_id: str | None, agent_ids: Collection[str]
) -> frozenset[str] | None:
    """The effective instance scope, or ``None`` when there is none.

    Args:
        agent_id: An optional single agent identifier.
        agent_ids: Additional agent identifiers.

    Returns:
        The union of both, or ``None`` when neither was supplied.
    """
    ids = set(agent_ids)
    if agent_id is not None:
        ids.add(agent_id)
    return frozenset(ids) if ids else None


class RoleProjection:
    """Materialise ``RoleComponent`` from the role event stream.

    The spec supplies the capability policy; the event supplies the
    persona and instructions the runtime assigned. An
    instance-scoped projection also seeds the declared policy onto
    in-scope views that carry no ``RoleComponent``, so gate 2 is
    closed before the first role event.

    Pure: the same ``(world, events)`` yields the same ``World``. The
    dispatcher replays ticks during recovery, and a projection that is
    not pure breaks replay.

    Attributes:
        spec: The declared persona and capability policy.
        event_type: The role event type this projection listens to.
        agent_id: Optional single agent identifier to scope to.
        agent_ids: Additional agent identifiers to scope to.
        match_persona: When ``True``, only events whose payload
            ``persona`` matches ``spec.persona`` are projected.
        scope: The effective instance scope -- ``agent_id`` union
            ``agent_ids`` -- or ``None`` when the projection is not
            instance-scoped. Only an instance-scoped projection seeds.
    """

    __slots__ = (
        "_agent_id",
        "_agent_ids",
        "_event_type",
        "_match_persona",
        "_scope",
        "_spec",
    )

    def __init__(
        self,
        spec: RoleSpec,
        event_type: str,
        *,
        agent_id: str | None = None,
        agent_ids: Collection[str] = (),
        match_persona: bool = False,
    ) -> None:
        self._spec = spec
        self._event_type = event_type
        self._agent_id = agent_id
        self._agent_ids = frozenset(agent_ids)
        self._match_persona = match_persona
        self._scope = _instance_scope(agent_id, self._agent_ids)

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
        """Optional single agent identifier this projection is scoped to."""
        return self._agent_id

    @property
    def agent_ids(self) -> frozenset[str]:
        """The additional agent identifiers this projection is scoped to."""
        return self._agent_ids

    @property
    def match_persona(self) -> bool:
        """Whether events must match ``spec.persona`` to be projected."""
        return self._match_persona

    @property
    def scope(self) -> frozenset[str] | None:
        """The effective instance scope, or ``None`` when unscoped."""
        return self._scope

    def _matches(self, event: Event) -> bool:
        """Return ``True`` when ``event`` is in scope for this projection."""
        if event.event_type != self._event_type:
            return False
        if self._scope is not None and event.agent_id not in self._scope:
            return False
        return not (
            self._match_persona and event.data.get("persona") != self._spec.persona
        )

    def __call__(self, world: World, events: list[Event]) -> World:
        """Project the role events of this batch and seed the policy.

        Args:
            world: The post-base-fold world.
            events: The batch of new events.

        Returns:
            A new world with the role component materialised on the
            agents the events name and seeded on the in-scope agents
            that carry none, or the same world when nothing changed.
        """
        new_views = dict(world.views)
        changed = False

        for event in events:
            if not self._matches(event):
                continue
            view = new_views.get(event.agent_id)
            if view is None:
                # The base fold did not create a view for this agent.
                continue
            components = dict(view.components)
            components[RoleComponent] = self._component_from(event)
            new_views[event.agent_id] = replace(view, components=components)
            changed = True

        if self._scope is not None:
            for agent_id in self._scope:
                view = new_views.get(agent_id)
                if view is None or RoleComponent in view.components:
                    continue
                components = dict(view.components)
                components[RoleComponent] = self._spec.to_component()
                new_views[agent_id] = replace(view, components=components)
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

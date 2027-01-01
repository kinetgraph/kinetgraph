# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""agents._projection -- install the declared tool policy on the view.

ADR-088 §2.6: the framework has no projection that materialises
``RoleComponent``; each vertical invents its own. This is the
framework's member of the projection family, alongside
``FSMProjection`` and ``SagaProjection``.

Seeding -- gate 2 is closed by default
--------------------------------------
``has_tool_access(None, tool)`` returns ``True``, so an agent whose
view carries no ``RoleComponent`` may request any tool. This
projection therefore **seeds** the declared policy onto every
in-scope view that carries none.

It reads no event. The policy is static configuration, and the role
event that once carried a persona and instructions is gone: gate 2
never read either field, and nothing in the framework consumed the
instructions.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import replace
from typing import TYPE_CHECKING

from kntgraph.core.components.role import RoleComponent
from kntgraph.core.world import World

if TYPE_CHECKING:
    from kntgraph.agents._definition import ToolPolicy
    from kntgraph.core.event import Event


def _require_scope(
    subject: str, agent_id: str | None, agent_ids: Collection[str]
) -> None:
    """Refuse an unscoped projection or derivation.

    Args:
        subject: What is being derived, for the message.
        agent_id: An optional single agent identifier.
        agent_ids: Additional agent identifiers.

    Raises:
        ValueError: When neither is supplied.
    """
    if agent_id is None and not agent_ids:
        raise ValueError(
            f"{subject} requires an explicit scope: pass agent_id or agent_ids. "
            "An unscoped role projection would write this agent's tool policy "
            "onto every agent in the dispatcher."
        )


def _instance_scope(agent_id: str | None, agent_ids: Collection[str]) -> frozenset[str]:
    """The effective instance scope: ``agent_id`` union ``agent_ids``.

    Args:
        agent_id: An optional single agent identifier.
        agent_ids: Additional agent identifiers.

    Returns:
        The union of both, empty when neither was supplied.
    """
    ids = set(agent_ids)
    if agent_id is not None:
        ids.add(agent_id)
    return frozenset(ids)


class RoleProjection:
    """Install ``RoleComponent`` from the declared policy.

    Pure: the same world yields the same ``World``. The dispatcher
    replays ticks during recovery, and a projection that is not pure
    breaks replay.

    An explicit scope is mandatory. An unscoped projection would write
    one agent's policy onto every agent in the dispatcher, so it is
    refused at construction.

    Attributes:
        spec: The declared capability policy.
        agent_id: Optional single agent identifier to scope to.
        agent_ids: Additional agent identifiers to scope to.
        scope: The effective instance scope -- ``agent_id`` union
            ``agent_ids``.
    """

    __slots__ = ("_agent_id", "_agent_ids", "_scope", "_spec")

    def __init__(
        self,
        spec: ToolPolicy,
        *,
        agent_id: str | None = None,
        agent_ids: Collection[str] = (),
    ) -> None:
        _require_scope("RoleProjection", agent_id, agent_ids)
        scope = _instance_scope(agent_id, agent_ids)
        self._spec = spec
        self._agent_id = agent_id
        self._agent_ids = frozenset(agent_ids)
        self._scope = scope

    @property
    def spec(self) -> ToolPolicy:
        """The declared capability policy."""
        return self._spec

    @property
    def agent_id(self) -> str | None:
        """Optional single agent identifier this projection is scoped to."""
        return self._agent_id

    @property
    def agent_ids(self) -> frozenset[str]:
        """The additional agent identifiers this projection is scoped to."""
        return self._agent_ids

    @property
    def scope(self) -> frozenset[str]:
        """The effective instance scope."""
        return self._scope

    def __call__(self, world: World, events: list[Event]) -> World:
        """Seed the declared policy onto every in-scope view that lacks it.

        Args:
            world: The post-base-fold world.
            events: The batch of new events. Unused: the policy is
                static configuration, so no event can change it.

        Returns:
            A new world with the component seeded, or the same world
            when nothing changed.
        """
        new_views = dict(world.views)
        changed = False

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


__all__ = ["RoleProjection"]

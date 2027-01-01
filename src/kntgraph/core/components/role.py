# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
core.components.role -- the agent's tool policy component (ADR-060 §3.0).

The :class:`RoleComponent` is the canonical ECS
representation of the policy gate 2 reads. It carries:

  - ``allowed_tools``: the explicit allow-list of
    tool names the agent can request. An agent with
    ``allowed_tools=[]`` is forbidden to request any
    tool; the gate short-circuits with an
    ``intent.validation_failed`` event when the
    policy does not include the target tool.

**Why a Component, not raw dict.** Mirrors the
:class:`SessionComponent` / :class:`ProfileComponent`
pattern (ADR-042 §2.1): the policy is state the
system reads by class. The
``allowed_tools`` list is the agent's policy; the
WorkerManager's per-tool ``ToolACL`` (ADR-066 §5
gate 1) is the principal's policy. The two
gates together form the
:ref:`Three-Gate Model <adr-060>`:

  1. **System-level** (gate 2): ``RoleComponent.allowed_tools``.
  2. **Worker-level** (gate 1): ``WorkerManager.acl_for(name).check(principal)``.
  3. **Tool-level** (the LLM worker itself): the worker's
     own ``invoke`` implementation (LLM workers do not
     consult ``ToolACL``; they execute the request).

A request that survives gate 2 still has to pass gate 1
(the principal). A request that survives both runs.

**Default behaviour.** The component is optional;
a system that does not install a ``RoleComponent``
on the view falls back to the legacy unconditional
emission (gate 2 not enforced). A declarative agent
never falls back: its ``RoleProjection`` seeds the
declared policy onto every in-scope view.

**Field drift is forbidden.** The component fields
mirror the equivalent fields in
``src/kntgraph/cli/templates/routing/components.py.jinja``.
Any change requires a corresponding change to the
template.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from kntgraph.core.world.component import DomainComponent, restore_with_defaults


@dataclass(frozen=True, slots=True)
class RoleComponent(DomainComponent):
    """
    The agent's tool policy (ADR-060 §3.0).

    The component is what gate 2 reads: :func:`has_tool_access`
    consults :attr:`allowed_tools` and nothing else. It carries no
    persona and no instructions -- the declaration's ``ToolPolicy`` is
    the only thing that writes it.

    Args:
        allowed_tools: the explicit allow-list of
            tool names. Defaults to ``[]`` (the
            agent is forbidden to request any tool
            when no allow-list is configured).
    """

    allowed_tools: list[str] = field(default_factory=list)

    #: The field-name layouts this component has been pickled with,
    #: oldest first. The newest entry must list the current fields in
    #: declaration order; ``restore_with_defaults`` matches a pickled
    #: state to a layout by length and refuses an unknown one.
    __checkpoint_layouts__: ClassVar[tuple[tuple[str, ...], ...]] = (
        ("persona", "instructions"),
        ("persona", "instructions", "allowed_tools"),
        ("allowed_tools",),
    )

    # A checkpoint written before a field was added restores with the
    # field's default instead of leaving the slot unset (ADR-005).
    __setstate__ = restore_with_defaults


def has_tool_access(role: RoleComponent | None, tool_name: str) -> bool:
    """Check whether the role permits the target tool.

    Returns ``True`` when ``role is None`` (the
    component is not installed; legacy behaviour
    is permissive). Returns ``True`` when
    ``tool_name`` is in ``role.allowed_tools``.
    Returns ``False`` otherwise (the role is
    installed but the tool is not in the
    allow-list).
    """
    if role is None:
        return True
    return tool_name in role.allowed_tools


__all__ = ["RoleComponent", "has_tool_access"]

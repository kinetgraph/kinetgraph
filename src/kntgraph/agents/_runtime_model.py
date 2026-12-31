# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""agents._runtime_model -- the derived runtime's value object (ADR-088).

What :func:`kntgraph.agents._runtime.derive_runtime` returns: the
systems and projections to register, plus the identifier the catalog
dedupes by. It repeats no field of the definition, so the two cannot
disagree.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kntgraph.core.system import WorldSystem
    from kntgraph.runner.reactive_extensions import WorldProjection

__all__ = ["AgentRuntime"]


@dataclass(frozen=True, slots=True)
class AgentRuntime:
    """The installable artifact derived from an ``AgentDefinition``.

    Ephemeral: built at install time and discarded. Exists so the
    derivation has a name and satisfies the ``Concordo`` Protocol
    without the definition storing derived state.

    Attributes:
        name: The derived identifier, ``agent:<definition name>``. The
            catalog dedupes by it, so two agents sharing a name would
            collide.
        systems: The ``WorldSystem`` instances to register.
        projections: The ``WorldProjection`` instances to register.
    """

    name: str
    systems: tuple[WorldSystem, ...]
    projections: tuple[WorldProjection, ...]

# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""agents._registry -- Explicit capability registry for declarative agents (ADR-093).

Separates agent definition data (YAML/JSON) from typed Python
capability implementations (``Specification``, ``DomainComponent``,
``RoleProjection``). No arbitrary ``importlib`` execution or ``eval``
is ever performed from configuration files.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import (
    TYPE_CHECKING,
)

from kntgraph.agents._projection import RoleProjection
from kntgraph.agents._spec_args import validate_spec_args
from kntgraph.concordos import (
    ContinuityToolUsed,
    DomainStateIs,
    ProfileTierIs,
    Specification,
    StepCompleted,
    StepFailed,
    StepResultEquals,
    StepTimedOut,
)
from kntgraph.core.world.component import DomainComponent

if TYPE_CHECKING:
    from kntgraph.core._typing import JsonValue

__all__ = ["AgentCapabilityRegistry", "AgentLoaderError"]


class AgentLoaderError(ValueError):
    """Structured error raised when an agent definition cannot be loaded."""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


def _validate_reg_name(name: str, kind: str, existing: Mapping[str, object]) -> None:
    if not name or not name.strip():
        raise ValueError(f"{kind} registry name must be a non-empty string.")
    if name in existing:
        raise ValueError(f"{kind} registry contains duplicate name {name!r}.")


class AgentCapabilityRegistry:
    """Explicit symbol table mapping symbolic names to typed Python capabilities."""

    __slots__ = ("_components", "_role_projections", "_specs")

    def __init__(self) -> None:
        self._specs: dict[str, type[Specification]] = {}
        self._components: dict[str, type[DomainComponent]] = {}
        self._role_projections: dict[str, type[RoleProjection]] = {}

    @classmethod
    def default(cls) -> AgentCapabilityRegistry:
        """Create a registry pre-populated with built-in framework Specifications."""
        registry = cls()
        for name, spec_cls in (
            ("domain_state_is", DomainStateIs),
            ("profile_tier_is", ProfileTierIs),
            ("continuity_tool_used", ContinuityToolUsed),
            ("step_completed", StepCompleted),
            ("step_failed", StepFailed),
            ("step_timed_out", StepTimedOut),
            ("step_result_equals", StepResultEquals),
        ):
            registry.register_spec(name, spec_cls)
        return registry

    def register_spec(
        self, name: str, spec_cls: type[Specification]
    ) -> AgentCapabilityRegistry:
        """Register a ``Specification`` subclass under a symbolic name."""
        _validate_reg_name(name, "Specification", self._specs)
        self._specs[name] = spec_cls
        return self

    def register_component(
        self, name: str, component_cls: type[DomainComponent]
    ) -> AgentCapabilityRegistry:
        """Register a concrete ``DomainComponent`` subclass under a symbolic name."""
        _validate_reg_name(name, "DomainComponent", self._components)
        if component_cls is DomainComponent:
            raise ValueError(
                "Cannot register abstract DomainComponent base; "
                "register a concrete subclass."
            )
        self._components[name] = component_cls
        return self

    def register_role_projection(
        self, name: str, projection_cls: type[RoleProjection]
    ) -> AgentCapabilityRegistry:
        """Register a ``RoleProjection`` subclass under a symbolic name."""
        _validate_reg_name(name, "RoleProjection", self._role_projections)
        if not issubclass(projection_cls, RoleProjection):
            raise ValueError(f"{projection_cls.__name__} must subclass RoleProjection.")
        self._role_projections[name] = projection_cls
        return self

    def resolve_spec(
        self,
        name: str,
        args: Mapping[str, JsonValue] | None = None,
        *,
        path: str = "<spec>",
    ) -> Specification:
        """Instantiate a registered ``Specification`` with validated kwargs.

        Args:
            name: The symbolic name the definition file used.
            args: The arguments the definition file supplied.
            path: The dotted path of the spec expression, for the error.

        Returns:
            The instantiated Specification.

        Raises:
            AgentLoaderError: When the name is unregistered, an
                argument's type does not match the declared field, or
                the constructor refuses the arguments.
        """
        spec_cls = self._specs.get(name)
        if spec_cls is None:
            raise AgentLoaderError(
                path, f"unregistered specification {name!r} in capability registry"
            )
        kwargs = dict(args) if args else {}
        validate_spec_args(spec_cls, kwargs, path=path, error_cls=AgentLoaderError)
        try:
            return spec_cls(**kwargs)
        except (TypeError, ValueError) as exc:
            raise AgentLoaderError(
                path, f"invalid arguments for specification {name!r}: {exc}"
            ) from exc

    def resolve_component(
        self, name: str, *, path: str = "<component>"
    ) -> type[DomainComponent]:
        """Resolve a registered ``DomainComponent`` subclass by name."""
        comp_cls = self._components.get(name)
        if comp_cls is None:
            raise AgentLoaderError(
                path, f"unregistered domain component {name!r} in capability registry"
            )
        return comp_cls

    def resolve_role_projection(
        self, name: str, *, path: str = "<role_projection>"
    ) -> type[RoleProjection]:
        """Resolve a registered ``RoleProjection`` subclass by name."""
        proj_cls = self._role_projections.get(name)
        if proj_cls is None:
            raise AgentLoaderError(
                path, f"unregistered role projection {name!r} in capability registry"
            )
        return proj_cls

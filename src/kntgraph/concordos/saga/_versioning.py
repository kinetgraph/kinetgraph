# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""concordos.saga._versioning -- Definition versioning & drain routing (ADR-092).

Centralises the pin-at-start / drain-in-flight / fail-fast mismatch
policy so ``SagaSystem``, ``SagaProjection``, and ``WorkflowSagaConcordo``
keep low cyclomatic complexity and a single source of truth.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING

from ._components import SagaProgressComponent
from ._records import _SagaSystemLike, emit

if TYPE_CHECKING:
    from kntgraph.concordos.base import ViewTrigger
    from kntgraph.concordos.saga._config import SagaConfig
    from kntgraph.core._typing import JsonValue
    from kntgraph.core.event import Event
    from kntgraph.core.world.view import AgentView
    from kntgraph.core.world.world import World

__all__ = [
    "check_saga_version",
    "concordo_name_for",
    "dispatch_versioned_agent",
    "extract_definition_version",
    "has_active_trigger",
    "should_fold_saga",
    "validate_version",
]


def has_active_trigger(config: SagaConfig) -> bool:
    """Return ``True`` when ``config`` should install/run ``SagaTriggerSystem``."""
    return config.trigger_event is not None and not config.drain_only


def validate_version(version: str, field_name: str) -> None:
    """Reject empty or whitespace-only definition version strings."""
    if not version or not version.strip():
        raise ValueError(f"{field_name} must be a non-empty string.")


def concordo_name_for(config: SagaConfig) -> str:
    """Return the Concordo identifier, suffixed with ``@<version>`` when draining."""
    if config.drain_only:
        return f"saga:{config.name}@{config.version}"
    return f"saga:{config.name}"


def extract_definition_version(data: Mapping[str, JsonValue]) -> str | None:
    """Read ``definition_version`` from a ``saga.<name>.started`` payload."""
    raw = data.get("definition_version")
    return raw if isinstance(raw, str) and raw.strip() else None


def should_fold_saga(
    config: SagaConfig,
    agent_events: Sequence[Event],
    base: SagaProgressComponent | None,
) -> bool:
    """Return ``True`` when ``config`` owns this batch's saga events.

    Prevents:
      - an unrelated saga projection from overwriting another saga's
        ``SagaProgressComponent`` when it received no events;
      - an active ``v2`` projection from overwriting an in-flight ``v1``
        instance's ``step_order`` during side-by-side draining.
    """
    prefix = f"saga.{config.name}."
    own_events = [e for e in agent_events if e.event_type.startswith(prefix)]
    if not own_events:
        return False

    started = [e for e in own_events if e.event_type == f"{prefix}started"]
    if started:
        effective_ver = extract_definition_version(started[-1].data)
    elif base is not None and base.saga_name == config.name:
        effective_ver = base.definition_version
    else:
        effective_ver = None

    if effective_ver is None:
        return not config.drain_only
    return effective_ver == config.version


def check_saga_version(
    saga: _SagaSystemLike,
    progress: SagaProgressComponent,
    trigger: ViewTrigger,
) -> tuple[bool, list[Event]]:
    """Decide whether ``saga`` should process ``progress`` for ``trigger``.

    Returns:
        ``(True, [])`` to continue normal dispatch;
        ``(False, [])`` to yield silently (draining or delegated version);
        ``(False, [version_mismatch_event])`` to fail fast on an
        unhandled definition version.
    """
    cfg = saga._cfg
    is_start = trigger.event_type == f"saga.{cfg.name}.started"
    actual = progress.definition_version

    if is_start:
        if cfg.drain_only:
            return False, []
        if actual is not None and actual != cfg.version:
            return False, [_mismatch_event(saga, progress, trigger, actual)]
        return True, []

    if actual is None:
        return (not cfg.drain_only), []
    if actual == cfg.version:
        return True, []
    if cfg.drain_only or actual in cfg.draining_versions:
        return False, []
    return False, [_mismatch_event(saga, progress, trigger, actual)]


def dispatch_versioned_agent(
    saga: _SagaSystemLike,
    view: AgentView,
    world: World,
    build_trigger: Callable[[AgentView], ViewTrigger | None],
    handle_agent: Callable[
        [AgentView, World, SagaProgressComponent, ViewTrigger], list[Event]
    ],
) -> list[Event]:
    """Guard missing component/trigger and enforce ADR-092 version routing."""
    progress = view.get_component(SagaProgressComponent)
    trigger = build_trigger(view) if progress is not None else None
    if progress is None or trigger is None:
        return []
    admitted, version_events = check_saga_version(saga, progress, trigger)
    if not admitted:
        return version_events
    return handle_agent(view, world, progress, trigger)


def _mismatch_event(
    saga: _SagaSystemLike,
    progress: SagaProgressComponent,
    trigger: ViewTrigger,
    actual_version: str,
) -> Event:
    """Emit ``saga.<name>.version_mismatch`` for operator intervention."""
    return emit(
        saga,
        trigger,
        event_type=f"saga.{saga._cfg.name}.version_mismatch",
        data={
            "saga_id": progress.saga_id,
            "expected_version": saga._cfg.version,
            "actual_version": actual_version,
        },
    )

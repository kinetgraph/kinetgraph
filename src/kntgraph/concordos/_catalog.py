# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""concordos._catalog -- the Concordo Protocol and its catalog (ADR-069 §3.2, §4).

A *Concordo* is a frozen bundle of ``(name, systems, projections)``;
the catalog iterates the bundles and registers them against a
dispatcher.

Two bundles sharing a ``name`` is a collision, not a dedupe: the
dispatcher keeps whichever one was registered first and the other
disappears without a trace, so the catalog refuses.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from kntgraph.core.system import WorldSystem
    from kntgraph.runner.reactive import ReactiveDispatcher
    from kntgraph.runner.reactive_extensions import WorldProjection

__all__ = ["Concordo", "ConcordoCatalog", "DuplicateConcordoNameError"]


@runtime_checkable
class Concordo(Protocol):
    """
    The public surface every Concordo exposes (ADR-069 §3.2).

    A Concordo is a frozen bundle of ``(name, systems,
    projections)``. The Protocol is structural; concrete
    bundles (``BusinessFSMConcordo``, ``WorkflowSagaConcordo``)
    are frozen dataclasses that satisfy it without explicit
    inheritance.

    ``name`` -- stable identifier
                (``fsm:KnowledgeLifecycle``,
                ``saga:EntityExtractionSaga``).
    ``systems`` -- tuple of ``WorldSystem`` instances the
                   dispatcher should register.
    ``projections`` -- tuple of ``WorldProjection`` instances
                       the dispatcher should register.

    The catalog (§4) iterates each bundle and calls the
    dispatcher's registration API. The application can
    also iterate ``concordo.systems`` directly when it
    needs explicit ordering.

    Side effects (DLQ ingestion, metrics, notifications)
    are wired by the application via
    ``dispatcher.subscribe`` (§5), not by the Concordo --
    Concordos stay pure and side-effect-free.
    """

    name: str
    systems: tuple[WorldSystem, ...]
    projections: tuple[WorldProjection, ...]


class DuplicateConcordoNameError(ValueError):
    """Raised when two Concordos in one catalog share a name."""


class ConcordoCatalog:
    """
    Bag of ``Concordo`` instances with fail-fast registration.

    ``install_all`` iterates each Concordo's ``systems`` and
    ``projections`` and calls
    ``dispatcher.add_system(...)`` /
    ``dispatcher.add_projection(...)`` -- the same
    registration API the framework exposes for any custom
    system or projection. A duplicate ``name`` raises
    :class:`DuplicateConcordoNameError`: registration is by name, so
    one of the two would never be installed.

    The catalog is sugar, not a required composition root:
    the application can iterate ``concordo.systems`` directly
    when it needs explicit ordering.
    """

    def __init__(self, *concordos: Concordo) -> None:
        self._concordos: dict[str, Concordo] = {}
        for concordo in concordos:
            if concordo.name in self._concordos:
                raise DuplicateConcordoNameError(
                    f"Two Concordos share the name {concordo.name!r}: the catalog "
                    f"registers by name, so one of them would never be installed. "
                    f"Give them different names."
                )
            self._concordos[concordo.name] = concordo

    def install_all(self, dispatcher: ReactiveDispatcher) -> None:
        for concordo in self._concordos.values():
            for system in concordo.systems:
                dispatcher.add_system(system)
            for projection in concordo.projections:
                dispatcher.add_projection(projection)

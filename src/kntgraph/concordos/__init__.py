# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
concordos -- composable behavioral patterns (ADR-069).

A *Concordo* is a named, composable behavioral pattern that
wires existing framework modules into a coherent end-to-end
behavior. This package provides the shared condition language
(the Specification Pattern) and the built-in Specifications
that both Concordos (BusinessFSM, WorkflowSaga) use.

Public surface:

  - ``base.Specification`` / ``StepContext`` /
    ``Composable`` / ``AndSpec`` / ``OrSpec`` / ``NotSpec``
    / ``ViewTrigger`` -- the condition language (ADR-069 §2).
  - ``specs.*`` -- the built-in Specifications (ADR-069 §2.3).
  - ``Concordo`` / ``ConcordoCatalog`` /
    ``DuplicateConcordoNameError`` -- the composition mechanism
    (ADR-069 §1.3.1, §3.2, §4), re-exported from ``_catalog``.
"""

from ._catalog import Concordo, ConcordoCatalog, DuplicateConcordoNameError
from ._context import (
    StepContext,
    build_step_context,
    collect_domain_components,
)
from ._domain import DomainStateIs, find_domain_component
from .base import (
    AndSpec,
    Composable,
    NotSpec,
    OrSpec,
    Specification,
    ViewTrigger,
)
from .specs import (
    ContinuityToolUsed,
    ProfileTierIs,
    StepCompleted,
    StepFailed,
    StepResultEquals,
    StepTimedOut,
)

__all__ = [
    # base
    "AndSpec",
    "Composable",
    # catalog
    "Concordo",
    "ConcordoCatalog",
    # context
    "build_step_context",
    "collect_domain_components",
    # specs
    "ContinuityToolUsed",
    "DomainStateIs",
    "DuplicateConcordoNameError",
    "NotSpec",
    "OrSpec",
    "ProfileTierIs",
    "Specification",
    "StepCompleted",
    "StepContext",
    "StepFailed",
    "StepResultEquals",
    "StepTimedOut",
    "ViewTrigger",
    "find_domain_component",
]

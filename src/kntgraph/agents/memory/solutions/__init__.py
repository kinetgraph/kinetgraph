# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
Solutions — the Solution tier of memory (ADR-010).

The Solution tier is **write-only knowledge** in FalkorDB
that captures reusable tool-call patterns. It is built
from the EventLog by:

  1. :class:`SolutionExtractor` (pure) walks a flat
     event list and turns each ``tool.*.requested`` /
     ``.completed`` / ``.failed`` pair into a
     :class:`SolutionCandidate` (Problem + Action +
     Outcome triple).

  2. ``SolutionExtractorSystem`` emits one
     ``solution.candidate_extracted`` event per candidate.

  3. :class:`SolutionPromoterSystem`
     (``kntgraph.agents.memory.solution_promoter``) rebuilds the
     candidate from that event, passes the tool data through the PII
     redactor (fail-closed) and hands it to the projector, which
     ``MERGE``s the Problem / Action / Outcome / Tool nodes and edges
     in FalkorDB.

Idempotency
-----------

A candidate is identified by its ``(request_event_id,
params_fingerprint)`` pair, so replaying the extractor produces the
same ``SolutionCandidate`` and the projector's ``MERGE`` collapses to
the same graph state.

Confidence bump
---------------

``SolutionExtractor.bump_confidence(candidates, events)``
is a pure function that scans the event history for the
same ``(problem_fingerprint, params_fingerprint)`` pair
appearing in N different agents. The bump is cross-agent
(ADR-010 Fase 4 — we ship the data path in Fase 2 because
the extractor is the natural owner). The threshold is the
bump step (default 2: seen in 2+ agents → +1 confidence).

This package does not import FalkorDB or Redis. The
Fase 3 promoter imports the FalkorDB adapter.

Package layout
--------------

* ``_values`` — frozen dataclasses (Problem, Action,
  Outcome, SolutionCandidate, PromoteStats).
* ``_fingerprints`` — pure hashing/parsing helpers
  (``fingerprint_problem``, ``fingerprint_params``,
  ``result_signature``, ``params_from_requested``,
  ``maybe_float``).
* ``_extractor_helpers`` — internal helpers
  (``_entities_to_tags``, ``_looks_like_cnpj``).
* ``_extractor`` — :class:`SolutionExtractor` (pure
  event history → list of candidates).
* ``_bus`` — :class:`SolutionPromotionBus` (FIFO queue).
* ``_promoter_helpers`` — internal ``redact_candidate``
  PII-gate logic.
* ``_promoter`` — :class:`SolutionPromoter` (adapter).

The ``ToolDescriptor`` dataclass lives in
:mod:`kntgraph.agents.tools.descriptors` (vertical-owned
shape decision). It is re-exported from here so the
Solution pipeline can be imported as a single namespace.

Iter 28 FU 8 (post-Iter 26): the legacy
``_compat.py`` module (with the
``is_tool_requested`` / ``is_tool_completed`` /
``is_tool_failed`` / ``tool_name_from_event_type``
wrappers) is **deleted**. The canonical helpers
live in :mod:`kntgraph.core.tool_event`:
``is_tool_event``, ``tool_name_of``,
``parse_tool_event``. Callers should import from
the canonical location. The behavior is preserved
(``tool_name_of`` returns ``None`` for non-tool
events; the legacy ``tool_name_from_event_type``
that raised ``ValueError`` is gone).
"""

from __future__ import annotations

from kntgraph.agents.memory.solutions._extractor import SolutionExtractor
from kntgraph.agents.memory.solutions._fingerprints import (
    fingerprint_params,
    fingerprint_problem,
    params_from_requested,
    result_signature,
)
from kntgraph.agents.memory.solutions._promoter_helpers import (
    RedactionResultLike,
    Redactor,
    redact_candidate,
)
from kntgraph.agents.memory.solutions._values import (
    Action,
    Outcome,
    Problem,
    SolutionCandidate,
)
from kntgraph.tools.descriptors import ToolDescriptor

__all__ = [
    "Action",
    "Outcome",
    "Problem",
    "RedactionResultLike",
    "Redactor",
    "SolutionCandidate",
    # Components
    "SolutionExtractor",
    # Value objects
    "ToolDescriptor",
    "fingerprint_params",
    # Pure helpers
    "fingerprint_problem",
    "params_from_requested",
    "redact_candidate",
    "result_signature",
]

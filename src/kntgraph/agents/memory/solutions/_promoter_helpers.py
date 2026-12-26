# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
Internal PII-gate logic for the Solution promoter.

``redact_candidate`` runs a candidate's problem text and action params
through the promoter's redactor and returns a NEW immutable
``SolutionCandidate`` with the redacted data. Failures surface as
exceptions: the promoter owns the policy (fail-closed — the candidate
is counted as ``pii_blocked`` and never written).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol

from kntgraph.agents.memory.solutions._values import (
    Action,
    JsonValue,
    Problem,
    SolutionCandidate,
)


class RedactionResultLike(Protocol):
    """Structural type for the redactor's return value.

    The vertical PII implementation (``PiiRedactionTool.redact``)
    returns a ``RedactionResult``, which exposes ``.redacted``.
    Declaring the shape here keeps this module free of an import of
    ``kntgraph.agents.tools.pii`` (the load-time cycle Iter 25 broke).
    """

    redacted: JsonValue


#: A redactor: ``await redactor(payload)`` returns something exposing
#: ``.redacted``. ``PiiRedactionTool(...).redact`` satisfies it — the
#: redactor is a pure transformer, not a Tool (no idempotency key, no
#: ``Result`` envelope).
Redactor = Callable[[object], Awaitable[RedactionResultLike]]


async def redact_candidate(
    redactor: Redactor,
    candidate: SolutionCandidate,
) -> SolutionCandidate:
    """
    Run PII redaction on the candidate's text and params and return a
    NEW candidate with the redacted data.

    Two calls (problem text, action params). The payloads differ but the
    redaction is naturally idempotent (same input → same output), so no
    idempotency key is required at this layer. The original candidate is
    immutable, so a fresh one is built.
    """
    problem_redaction: RedactionResultLike = await redactor(candidate.problem.text)
    params_redaction: RedactionResultLike = await redactor(
        dict(candidate.action.params)
    )

    new_problem = Problem(
        fingerprint=candidate.problem.fingerprint,
        tags=candidate.problem.tags,
        text=str(problem_redaction.redacted),
    )
    # The redactor may have returned a non-dict (it walked a string, so
    # the result is the redacted string). We coerce back to dict for the
    # params field.
    new_params: JsonValue = params_redaction.redacted
    if not isinstance(new_params, dict):
        new_params = {"value": str(new_params)}
    new_action = Action(
        request_event_id=candidate.action.request_event_id,
        tool_name=candidate.action.tool_name,
        params_fingerprint=candidate.action.params_fingerprint,
        params=new_params,
    )
    return SolutionCandidate(
        problem=new_problem,
        action=new_action,
        outcome=candidate.outcome,
        source_agent_id=candidate.source_agent_id,
        confidence=candidate.confidence,
        source_request_event_id=candidate.source_request_event_id,
        source_result_event_id=candidate.source_result_event_id,
    )

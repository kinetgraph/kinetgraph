# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The redactor contract and the fail-closed gate of the promoter (ADR-095).

``Redactor`` is a public alias: a caller must be able to import it to
annotate its own redactor, and it must describe the shape the call site
uses (``await redactor(payload)``). A redactor that fails blocks the
candidate: the promoter counts it as ``pii_blocked`` and never hands the
raw candidate to the projector.
"""

from __future__ import annotations

import importlib
from collections.abc import Awaitable
from typing import get_args, get_origin

import pytest

from kntgraph.agents.memory.solution_promoter import (
    Redactor,
    SolutionPromoterSystem,
)
from kntgraph.agents.memory.solutions import (
    Action,
    Outcome,
    Problem,
    SolutionCandidate,
    redact_candidate,
)
from kntgraph.agents.tools.pii import RedactionResult
from kntgraph.core.event import CorrelationContext, Event

_HELPER_MODULE = "kntgraph.agents.memory.solutions._promoter_helpers"


def _candidate() -> SolutionCandidate:
    """A minimal valid candidate with text and params to redact."""
    return SolutionCandidate(
        problem=Problem(fingerprint="fp-1", text="ACME 12.345.678/0001-95"),
        action=Action(
            request_event_id="req-1",
            tool_name="emit",
            params_fingerprint="pf-1",
            params={"cnpj": "12.345.678/0001-95"},
        ),
        outcome=Outcome(status="completed"),
        source_agent_id="agent-1",
    )


class _FailingRedactor:
    """A redactor whose PII tool is down."""

    async def __call__(self, payload: object) -> RedactionResult:
        raise RuntimeError("pii tool down")


class _RecordingProjector:
    """A projector that records every candidate it was asked to write."""

    def __init__(self) -> None:
        self.candidates: list[SolutionCandidate] = []

    async def upsert(self, candidate: SolutionCandidate) -> int:
        self.candidates.append(candidate)
        return 4


class _SyncRedactor:
    """A callable that returns a result instead of a coroutine."""

    def __call__(self, payload: object) -> RedactionResult:
        return RedactionResult(redacted="redacted", counts={}, level=1)


class _StringifyingRedactor:
    """A redactor that answers every payload with a bare string."""

    async def __call__(self, payload: object) -> RedactionResult:
        redacted = (
            "ACME <PII:id>"
            if isinstance(payload, str)
            else "12.345.678/0001-95 redacted"
        )
        return RedactionResult(redacted=redacted, counts={}, level=1)


def _candidate_event() -> Event:
    """The flat event the extractor system emits for a candidate."""
    return Event.create(
        event_type="solution.candidate_extracted",
        agent_id="agent-1",
        event_class="domain",
        data={
            "request_event_id": "req-1",
            "tool_name": "emit",
            "params": {"cnpj": "12.345.678/0001-95"},
            "requested_at": "2026-12-26T12:00:00+00:00",
            "completion_status": "completed",
            "latency_ms": 1.0,
            "cross_agent_count": 1,
        },
        correlation=CorrelationContext.new(),
    )


def test_the_redactor_alias_is_importable_at_runtime() -> None:
    """A caller annotating its own redactor must be able to import the alias."""
    module = importlib.import_module(_HELPER_MODULE)

    assert module.Redactor is Redactor


def test_the_redactor_alias_returns_an_awaitable() -> None:
    """The call site is ``await redactor(payload)``, so the alias must say so."""
    module = importlib.import_module(_HELPER_MODULE)

    result_type = get_args(module.Redactor)[-1]

    assert get_origin(result_type) is Awaitable


@pytest.mark.asyncio
async def test_a_sync_callable_shaped_like_the_alias_cannot_be_a_redactor() -> None:
    """A callable that returns a result instead of a coroutine blows up.

    The alias describes ``await redactor(payload)``; a sync callable that
    literally matches the old shape fails at the ``await``.
    """

    with pytest.raises(TypeError, match=r"can't be (awaited|used in 'await')"):
        await redact_candidate(_SyncRedactor(), _candidate())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_redactor_that_returns_a_string_for_params_is_coerced_to_a_dict() -> (
    None
):
    """A redactor that walked a string returns a string; params stay a dict."""

    redacted = await redact_candidate(_StringifyingRedactor(), _candidate())

    assert redacted.problem.text == "ACME <PII:id>"
    assert redacted.action.params == {"value": "12.345.678/0001-95 redacted"}


@pytest.mark.asyncio
async def test_a_failing_redactor_never_hands_the_raw_candidate_to_the_projector() -> (
    None
):
    """Fail-closed: the projector is not called and the candidate is counted."""
    projector = _RecordingProjector()
    system = SolutionPromoterSystem(
        tenant_id="t-1",
        projector=projector,
        redactor=_FailingRedactor(),
    )

    out = await system([_candidate_event()])

    assert projector.candidates == []
    assert out[0].data["status"] == "pii_blocked"
    assert system.stats.pii_blocked == 1
    assert system.stats.upserts == 0

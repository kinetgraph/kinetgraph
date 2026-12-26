# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
kntgraph.agents.memory.solution_promoter -- ``SolutionPromoterSystem``.

ADR-034 / ADR-095: the I/O ``WorldSystem`` that consumes
``solution.candidate_extracted`` events, rebuilds each
``SolutionCandidate``, runs it through the PII gate and writes it to
FalkorDB through a projector. Emits ``solution.promoted`` events with
stats.

The promoter is the I/O counterpart of the pure
``SolutionExtractorSystem``. It runs in the ``ReactiveDispatcher`` loop
after the extractor; the dispatcher's outgoing events flow into the
promoter.

Two invariants:

  - **Fail-closed on PII.** A redactor that raises blocks the
    candidate: it is counted in ``pii_blocked`` and NOT written. The
    raw data never reaches the graph.
  - **Fail-soft on I/O.** A projector failure is counted in ``failed``
    and does not abort the pump.

A redactor is required: the promoter never writes unredacted data
(ADR-095 §2).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from kntgraph.agents.memory.solutions._extractor import SolutionExtractor
from kntgraph.agents.memory.solutions._promoter_helpers import (
    Redactor,
    redact_candidate,
)
from kntgraph.agents.memory.solutions._values import SolutionCandidate
from kntgraph.core.event.event import Event

#: The event the extractor system emits for one candidate.
_CANDIDATE_EVENT = "solution.candidate_extracted"

#: Redactor failures that block the candidate (fail-closed). Anything
#: else propagates: a bug in the gate must not look like a PII block.
_REDACTOR_ERRORS: tuple[type[BaseException], ...] = (
    ConnectionError,
    OSError,
    TimeoutError,
    ValueError,
    TypeError,
    RuntimeError,
    KeyError,
    AttributeError,
)

#: Projector failures that are counted and skipped (fail-soft).
_WRITE_ERRORS: tuple[type[BaseException], ...] = (
    ConnectionError,
    OSError,
    TimeoutError,
    ValueError,
    TypeError,
    RuntimeError,
    KeyError,
)


class SolutionProjectorLike(Protocol):
    """Subset of ``SolutionProjector`` used by the promoter.

    The protocol keeps the system decoupled from the concrete FalkorDB
    adapter (ADR-019): the promoter only needs ``upsert``.
    """

    async def upsert(self, candidate: SolutionCandidate) -> int:
        raise NotImplementedError  # pragma: no branch


@dataclass(frozen=True)
class PromoteStats:
    """Per-pump stats. Cumulative across pumps in the promoter instance.

    ``upserts`` counts candidates that landed in FalkorDB.
    ``pii_blocked`` counts candidates the PII gate refused (nothing was
    written). ``failed`` counts candidates whose projector I/O failed.
    """

    upserts: int = 0
    pii_blocked: int = 0
    failed: int = 0

    @property
    def total(self) -> int:
        return self.upserts + self.pii_blocked + self.failed


class SolutionPromoterSystem:
    """
    I/O WorldSystem: redacts and writes ``solution.candidate_extracted``
    events, then emits ``solution.promoted`` events with stats.

    The system is ``async``: both the PII redactor and the projector are
    awaitable, and the framework runs async systems in the dispatcher's
    loop.
    """

    def __init__(
        self,
        *,
        tenant_id: str,
        projector: SolutionProjectorLike,
        redactor: Redactor,
    ) -> None:
        """
        Args:
          tenant_id: the tenant whose graph is written.
          projector: a ``SolutionProjector`` (or anything with
            ``async upsert(candidate) -> int``).
          redactor: ``await redactor(payload)`` returning something with
            ``.redacted`` -- typically ``PiiRedactionTool(...).redact``.
            Required: the promoter never writes unredacted data.
        """
        if not tenant_id:
            raise ValueError("tenant_id must be set")
        self._tenant_id = tenant_id
        self._projector = projector
        self._redactor = redactor
        # Rebuilds the (Problem, Action, Outcome) triple from the flat
        # candidate event, with the same fingerprints and tags the
        # extractor computes.
        self._extractor = SolutionExtractor()
        # Cumulative stats; preserved across pumps.
        self._stats = PromoteStats()

    async def __call__(self, events: list[Event]) -> list[Event]:
        out: list[Event] = []
        counts: dict[str, int] = {"upserted": 0, "pii_blocked": 0, "failed": 0}
        for ev in events:
            if ev.event_type != _CANDIDATE_EVENT:
                continue
            status = await self._promote(ev)
            counts[status] += 1
            out.append(self._emit_promoted(ev, status=status))
        # Update cumulative stats (replace, not mutate).
        self._stats = PromoteStats(
            upserts=self._stats.upserts + counts["upserted"],
            pii_blocked=self._stats.pii_blocked + counts["pii_blocked"],
            failed=self._stats.failed + counts["failed"],
        )
        return out

    async def _promote(self, event: Event) -> str:
        """Redact and write one candidate; returns the outcome status.

        Fail-closed on PII: a redactor that raises writes nothing and the
        status is ``pii_blocked``. Fail-soft on I/O: a projector that
        raises returns ``failed`` and the pump continues.
        """
        candidate = await self._extractor.candidate_from_extracted(event)
        try:
            redacted = await redact_candidate(self._redactor, candidate)
        except _REDACTOR_ERRORS:
            return "pii_blocked"
        try:
            await self._projector.upsert(redacted)
        except _WRITE_ERRORS:
            return "failed"
        return "upserted"

    def _emit_promoted(
        self,
        source: Event,
        *,
        status: str,
    ) -> Event:
        """Emit ``solution.promoted`` carrying the source candidate's
        request_event_id and the promote status."""
        return Event.create(
            event_type="solution.promoted",
            agent_id=source.agent_id,
            event_class="domain",
            data={
                "request_event_id": source.data.get("request_event_id"),
                "status": status,
                "tenant_id": self._tenant_id,
            },
            correlation=source.correlation,
        )

    @property
    def stats(self) -> PromoteStats:
        return self._stats


__all__ = [
    "PromoteStats",
    "Redactor",
    "SolutionProjectorLike",
    "SolutionPromoterSystem",
]

# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The cadence policy for time-driven systems (ADR-096).

``derive_interval_s`` turns the deadlines a system enforces into the
interval the dispatcher has to invoke it with: ``min(deadlines) / 4``,
clamped to ``[CADENCE_FLOOR_S, CADENCE_CEILING_S]``. The tests pin each
arm of the policy, including the one that has no deadline to derive from.
"""

from __future__ import annotations

import pytest

from kntgraph.core.cadence import (
    CADENCE_CEILING_S,
    CADENCE_DIVISOR,
    CADENCE_FLOOR_S,
    derive_interval_s,
)


def test_the_smallest_deadline_drives_the_interval() -> None:
    """A quarter of the tightest deadline, whatever the others are."""
    assert derive_interval_s([20.0, 8.0]) == pytest.approx(8.0 / CADENCE_DIVISOR)


def test_a_tiny_deadline_is_clamped_to_the_floor() -> None:
    """A deadline that would spin the loop is clamped."""
    assert derive_interval_s([0.05]) == pytest.approx(CADENCE_FLOOR_S)


def test_a_huge_deadline_is_clamped_to_the_ceiling() -> None:
    """A deadline that would blind the sweeper is clamped."""
    assert derive_interval_s([3600.0]) == pytest.approx(CADENCE_CEILING_S)


def test_no_deadline_yields_the_ceiling() -> None:
    """A system with nothing to enforce may sweep as slowly as allowed."""
    assert derive_interval_s([]) == pytest.approx(CADENCE_CEILING_S)


def test_non_positive_deadlines_are_ignored() -> None:
    """A zero or negative deadline is not a deadline: it must not divide."""
    assert derive_interval_s([0.0, -1.0]) == pytest.approx(CADENCE_CEILING_S)
    assert derive_interval_s([0.0, 8.0]) == pytest.approx(8.0 / CADENCE_DIVISOR)

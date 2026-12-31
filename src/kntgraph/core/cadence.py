# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""
core.cadence -- the cadence policy for time-driven systems (ADR-096).

A system that enforces deadlines (a saga timeout, a tool-call TTL) declares
how often the dispatcher has to invoke it. The cadence is *derived* from
the deadlines the system enforces, so the declared times drive the sweep
rate instead of a constant nobody can justify.

The policy in one line: sweep at ``deadline / CADENCE_DIVISOR``, clamped
to ``[CADENCE_FLOOR_S, CADENCE_CEILING_S]``. A deadline is therefore
noticed at most a quarter of itself late, a tiny declared deadline cannot
turn the loop into a spin, and a huge one cannot blind it.
"""

from __future__ import annotations

from collections.abc import Iterable

#: A time-driven system sweeps at ``deadline / CADENCE_DIVISOR``.
CADENCE_DIVISOR = 4

#: Never sweep faster than this: a tiny declared deadline must not spin.
CADENCE_FLOOR_S = 0.1

#: Never sweep slower than this: a huge declared deadline must not blind us.
CADENCE_CEILING_S = 5.0

__all__ = [
    "CADENCE_CEILING_S",
    "CADENCE_DIVISOR",
    "CADENCE_FLOOR_S",
    "derive_interval_s",
]


def derive_interval_s(deadlines_s: Iterable[float]) -> float:
    """The sweep interval for a system that enforces ``deadlines_s``.

    Args:
        deadlines_s: the deadlines the system checks, in seconds. Values
            that are not positive are ignored; an empty iterable yields
            the ceiling (the system has nothing to enforce, so it may
            sweep as slowly as the policy allows).

    Returns:
        ``min(deadlines_s) / CADENCE_DIVISOR``, clamped to
        ``[CADENCE_FLOOR_S, CADENCE_CEILING_S]``.
    """
    values = [deadline for deadline in deadlines_s if deadline > 0]
    if not values:
        return CADENCE_CEILING_S
    raw = min(values) / CADENCE_DIVISOR
    return min(max(raw, CADENCE_FLOOR_S), CADENCE_CEILING_S)

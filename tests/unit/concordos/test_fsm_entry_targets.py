# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ``tool_name_from_entry_event`` (ADR-071 §3.4).

An FSM ``on_entry`` target is either a domain event type or a
``tool.<name>.requested`` request. The parser is the single place
that tells the two apart, so the FSM system and the agent
definition's tool derivation cannot disagree.
"""

from __future__ import annotations

import pytest

from kntgraph.concordos.fsm import tool_name_from_entry_event


def test_tool_request_target_yields_the_tool_name() -> None:
    """``tool.<name>.requested`` yields ``<name>``."""
    assert tool_name_from_entry_event("tool.charge.requested") == "charge"


def test_domain_event_target_yields_none() -> None:
    """A domain event type is not a tool request."""
    assert tool_name_from_entry_event("order.approved") is None


@pytest.mark.parametrize(
    "entry_type",
    [
        "tool.charge.completed",
        "tool.charge.requested.extra",
        "charge.requested",
        "tool..requested",
        "",
    ],
)
def test_malformed_or_foreign_targets_yield_none(entry_type: str) -> None:
    """Only the exact ``tool.<name>.requested`` form names a tool."""
    assert tool_name_from_entry_event(entry_type) is None

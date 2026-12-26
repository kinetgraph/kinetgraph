# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""``RuleBasedChatSystem`` matching and view handling (ADR-049).

``test_rule_based.py`` covers rule registration; this file drives
``__call__`` / ``_handle_view`` / ``_match_rule``: which rule wins, which
is skipped (tenant, persona glob, message needle), the miss that leaves
the fallback to the next system, and the three view guards.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from uuid import uuid4

from kntgraph.agents.role_systems import ChatRule, RuleBasedChatSystem
from kntgraph.core._typing import JsonValue
from kntgraph.core.components.memory import SessionComponent
from kntgraph.core.event import Event
from kntgraph.core.world import AgentView, World
from kntgraph.testing.world_builder import WorldBuilder

MESSAGE = "I want a refund"


def _session(tenant_id: str = "tenant-A") -> SessionComponent:
    """A session carrying the tenant the rules are scoped by."""
    return SessionComponent(
        session_id="sess-1",
        user_id="u-1",
        tenant_id=tenant_id,
        messages=(),
        context={},
        started_at=0.0,
        ended_at=None,
        intent_event_id=None,
    )


def _view(
    *,
    message: str | None = MESSAGE,
    tenant_id: str = "tenant-A",
    components: Mapping[str | type, JsonValue | SessionComponent] | None = None,
    agent_id: str = "agent-1",
) -> AgentView:
    """A view with a ``user.intent`` payload and a session, unless overridden."""
    if components is None:
        components = {
            "user.intent": {"message": message},
            SessionComponent: _session(tenant_id),
        }
    return AgentView(
        agent_id=agent_id,
        components=components,
        last_event_id=str(uuid4()),
    )


def _world(*views: AgentView) -> World:
    """A world holding ``views``, with the storage kept in sync."""
    builder = WorldBuilder()
    for view in views:
        builder = builder.with_agent(view)
    return builder.build()


class _ReadOnlyComponents(Mapping[str | type, JsonValue | SessionComponent]):
    """A components bag that is a ``Mapping`` but not a ``dict``.

    ``AgentView.components`` is typed as a read-only view, so a caller may
    hand a system something that is not a plain dict; the rule system has
    to skip such a view instead of failing on it.
    """

    def __init__(self, data: Mapping[str | type, JsonValue | SessionComponent]) -> None:
        self._data = dict(data)

    def __getitem__(self, key: str | type) -> JsonValue | SessionComponent:
        return self._data[key]

    def __iter__(self) -> Iterator[str | type]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)


def _reply(events: list[Event]) -> str:
    """The deterministic reply carried by the single emitted event."""
    assert len(events) == 1, events
    assert events[0].event_type == "chat.reply.generated"
    return str(events[0].data["output"]["reply"])


def test_a_matching_rule_emits_the_deterministic_reply() -> None:
    """A rule whose tenant, persona and needle match short-circuits the LLM."""
    system = RuleBasedChatSystem(
        rules=[ChatRule(message_pattern="refund", response="Contact billing.")]
    )

    assert _reply(system(_world(_view()))) == "Contact billing."


def test_a_rule_for_another_tenant_is_skipped() -> None:
    """A tenant-scoped rule does not answer another tenant."""
    system = RuleBasedChatSystem(
        rules=[
            ChatRule(tenant_id="tenant-B", message_pattern="refund", response="B"),
            ChatRule(tenant_id="tenant-A", message_pattern="refund", response="A"),
        ]
    )

    assert _reply(system(_world(_view(tenant_id="tenant-A")))) == "A"


def test_a_rule_whose_persona_glob_does_not_match_is_skipped() -> None:
    """The persona glob is evaluated against the system's persona."""
    system = RuleBasedChatSystem(
        rules=[
            ChatRule(
                persona_pattern="support-*",
                message_pattern="refund",
                response="support",
            ),
            ChatRule(persona_pattern="*", message_pattern="refund", response="any"),
        ],
        persona="billing",
    )

    assert _reply(system(_world(_view()))) == "any"


def test_a_rule_whose_needle_is_absent_is_skipped() -> None:
    """A rule whose message pattern is not in the message is skipped."""
    system = RuleBasedChatSystem(
        rules=[
            ChatRule(message_pattern="hours", response="hours"),
            ChatRule(message_pattern="refund", response="refund"),
        ]
    )

    assert _reply(system(_world(_view()))) == "refund"


def test_an_empty_needle_matches_any_message() -> None:
    """A rule without a message pattern matches whatever the user said."""
    system = RuleBasedChatSystem(rules=[ChatRule(response="anything")])

    assert _reply(system(_world(_view(message="hello there")))) == "anything"


def test_no_rule_matches_leaves_the_fallback_to_the_next_system() -> None:
    """A miss emits nothing: the next system in the stack handles it."""
    system = RuleBasedChatSystem(
        rules=[ChatRule(tenant_id="tenant-B", message_pattern="refund", response="B")]
    )

    assert system(_world(_view(tenant_id="tenant-A"))) == []


def test_an_empty_rule_table_misses() -> None:
    """With no rules registered every request misses."""
    assert RuleBasedChatSystem()(_world(_view())) == []


def test_a_view_without_a_request_event_is_ignored() -> None:
    """A view whose latest event is not ``user.intent`` is skipped."""
    system = RuleBasedChatSystem(
        rules=[ChatRule(message_pattern="refund", response="Contact billing.")]
    )
    silent = _view(components={SessionComponent: _session()}, agent_id="agent-2")

    events = system(_world(_view(), silent))

    assert _reply(events) == "Contact billing."


def test_a_view_whose_components_are_not_a_dict_is_ignored() -> None:
    """The components bag must be a plain dict; a read-only view is skipped."""
    system = RuleBasedChatSystem(
        rules=[ChatRule(message_pattern="refund", response="Contact billing.")]
    )
    view = _view(
        components=_ReadOnlyComponents(
            {"user.intent": {"message": MESSAGE}, SessionComponent: _session()}
        )
    )

    assert system(_world(view)) == []


def test_a_request_payload_that_is_not_a_mapping_is_ignored() -> None:
    """A ``user.intent`` payload that is not a mapping carries no message."""
    system = RuleBasedChatSystem(
        rules=[ChatRule(message_pattern="refund", response="Contact billing.")]
    )
    view = _view(components={"user.intent": "raw text", SessionComponent: _session()})

    assert system(_world(view)) == []

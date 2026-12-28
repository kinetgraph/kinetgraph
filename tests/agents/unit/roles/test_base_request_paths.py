# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The request-phase branches of ``_BaseRoleSystem`` (ADR-060 §3.0).

Each test builds a small view and exercises one branch: no event id, no
declared request event, a payload that is not a mapping, a payload
without a known text key, a non-string value, a repeated event, an empty
input, and a completion with no pending input.
"""

from __future__ import annotations

from uuid import uuid4

from kntgraph.agents.role_systems import ChatRoleSystem
from kntgraph.agents.role_systems._base import _BaseRoleSystem
from kntgraph.core._typing import JsonValue
from kntgraph.core.components.memory import SessionComponent
from kntgraph.core.world import AgentView, World
from kntgraph.core.world.components import ToolCallCompletion
from kntgraph.testing.world_builder import WorldBuilder


def _session() -> SessionComponent:
    """A session the role system needs before it acts on ``user.intent``."""
    return SessionComponent(
        session_id="sess-1",
        user_id="u-1",
        tenant_id="t-1",
        messages=(),
        context={},
        started_at=0.0,
        ended_at=None,
        intent_event_id=None,
    )


def _view(
    *,
    payload: JsonValue = None,
    session: bool = True,
    last_event_id: str | None = None,
    completions: dict[str, ToolCallCompletion] | None = None,
) -> AgentView:
    """A view carrying ``user.intent`` (when ``payload`` is given) and a session."""
    components: dict[
        str | type, JsonValue | SessionComponent | dict[str, ToolCallCompletion]
    ] = {}
    if payload is not None:
        components["user.intent"] = payload
    if session:
        components[SessionComponent] = _session()
    if completions is not None:
        components["tool_completions"] = completions
    return AgentView(
        agent_id="agent-1",
        components=components,
        last_event_id=last_event_id or str(uuid4()),
    )


def _world(view: AgentView) -> World:
    """A one-agent world holding ``view``, with the storage kept in sync."""
    return WorldBuilder().with_agent(view).build()


def test_is_request_event_without_an_event_id() -> None:
    """No event id means nothing to react to."""
    system = ChatRoleSystem()

    assert system._is_request_event(_view(payload={"message": "hi"}), None) is False


def test_is_request_event_without_a_declared_request_type() -> None:
    """A role system that declares no request event reacts to nothing."""

    class _NoRequestType(ChatRoleSystem):
        REQUEST_EVENT_TYPE = ""

    system = _NoRequestType()

    assert system._is_request_event(_view(payload={"message": "hi"}), "evt-1") is False


def test_read_new_input_with_a_non_mapping_payload() -> None:
    """A payload that is not a mapping carries no input."""
    system = ChatRoleSystem()

    assert system._read_new_input(_view(payload="raw text")) == ""


def test_read_new_input_without_a_known_key() -> None:
    """A mapping without a known text key falls back to its own text."""
    system = ChatRoleSystem()
    payload = {"other": "x"}

    assert system._read_new_input(_view(payload=payload)) == str(payload)


def test_read_new_input_skips_a_non_string_value() -> None:
    """A known key holding a non-string is skipped for the next one."""
    system = ChatRoleSystem()
    payload = {"message": 42, "task": "ok"}

    assert system._read_new_input(_view(payload=payload)) == "ok"


def test_a_repeated_event_is_not_a_new_request() -> None:
    """The same event id twice: the first call requests, the second idles."""
    system = ChatRoleSystem()
    event_id = str(uuid4())
    world = _world(_view(payload={"message": "hi"}, last_event_id=event_id))

    first = system(world)
    second = system(world)

    assert [event.event_type for event in first] == ["tool.chat_llm.requested"]
    assert second == []


def test_an_empty_input_emits_nothing() -> None:
    """A request event with no text produces no tool request."""
    system = ChatRoleSystem()

    assert system(_world(_view(payload={"message": ""}))) == []


def test_a_completion_without_a_pending_input_is_ignored() -> None:
    """A completion whose request the system no longer tracks emits nothing.

    ``_pending_agents`` and ``_pending_inputs`` are written together; a
    divergence between them (a bug elsewhere) must not build a
    completion event out of a missing input.
    """
    system: _BaseRoleSystem = ChatRoleSystem()
    system._pending_agents["req-1"] = "agent-1"
    view = _view(
        payload=None,
        session=True,
        last_event_id=str(uuid4()),
        completions={
            "req-1": ToolCallCompletion(
                request_event_id="req-1",
                status="completed",
                result={"text": "{}"},
            )
        },
    )

    assert system(_world(view)) == []

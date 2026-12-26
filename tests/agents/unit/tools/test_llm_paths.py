# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The LiteLLM tool's coercion and singleton paths (ADR-043, ADR-061 §4.3).

The streaming loop itself is exercised elsewhere; the tests here pin the
sentinels, the cost fallback, the ``response_format`` escape hatch, the
three shapes ``_dump_response`` must survive, ``_safe_dict`` and the lazy
transport.
"""

from __future__ import annotations

from typing import Any

from kntgraph.agents.tools.llm import (
    LiteLLMToolWorker,
    LiteLLMTransportAdapter,
    _compute_cost_usd,
    _safe_dict,
    _StreamDone,
    _StreamTimeout,
)
from kntgraph.tools.llm_transport import LLMRequest


def _request(**overrides: Any) -> LLMRequest:
    """A minimal ``LLMRequest`` with the given overrides."""
    base: dict[str, Any] = {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "hi"}],
        "temperature": 0.0,
        "max_tokens": 64,
    }
    base.update(overrides)
    return LLMRequest(**base)


def test_the_stream_sentinels_are_singletons() -> None:
    """A sentinel is one instance per process, however many times it is built."""
    assert _StreamDone() is _StreamDone()
    assert _StreamTimeout() is _StreamTimeout()


def test_the_transport_cost_is_the_fallback_when_litellm_cannot_price_it() -> None:
    """A response litellm cannot price falls back to the transport's own cost."""
    assert _compute_cost_usd({"_cost_usd": 0.25}) == 0.25


def test_response_format_is_forwarded_through_litellm_params() -> None:
    """``response_format`` rides in ``litellm_params`` so it survives the filter."""
    adapter = LiteLLMTransportAdapter()

    kwargs = adapter._build_completion_kwargs(
        _request(response_format={"type": "json_object"}), drop_params=True
    )

    assert kwargs["litellm_params"]["response_format"] == {"type": "json_object"}
    assert kwargs["drop_params"] is True


def test_dump_response_prefers_model_dump_then_dict_then_repr() -> None:
    """The three shapes a transport may return all end up JSON-serialisable."""
    adapter = LiteLLMTransportAdapter()

    class _Modelled:
        def model_dump(self) -> dict[str, Any]:
            return {"text": "hi"}

    class _Bare:
        def __repr__(self) -> str:
            return "<bare>"

    assert adapter._dump_response(_Modelled()) == {"text": "hi"}
    assert adapter._dump_response({"text": "hi"}) == {"text": "hi"}
    assert adapter._dump_response(_Bare()) == {"_repr": "<bare>"}


def test_safe_dict_copies_a_plain_dict() -> None:
    """A dict is copied, not aliased."""
    source = {"a": 1}

    copied = _safe_dict(source)

    assert copied == source
    assert copied is not source


def test_the_transport_is_created_once_and_cached() -> None:
    """The worker builds its transport lazily and keeps it."""
    worker = LiteLLMToolWorker()

    first = worker._get_transport()

    assert worker._get_transport() is first

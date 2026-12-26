# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The ``IntentRequest.args`` JSON-value validation (ADR-012 §2.2).

``args`` crosses the HTTP boundary into ``Event.data``, which is typed
``Mapping[str, JsonValue]``. The validator refuses anything the wire
cannot carry, so a non-serialisable leaf fails at the boundary instead
of inside ``EventLog.append``.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from pydantic import ValidationError

from kntgraph.api.schemas import IntentRequest


def _request(args: dict[str, object]) -> IntentRequest:
    """Build a ``tool.invoke`` intent carrying ``args``."""
    return IntentRequest(type="tool.invoke", tool="fake.echo", args=args)


def test_nested_mapping_and_list_are_accepted() -> None:
    """Mappings and lists of JSON scalars pass and round-trip."""
    request = _request({"order": {"id": "ord-1", "lines": [1, "a", None]}})

    assert request.args == {"order": {"id": "ord-1", "lines": [1, "a", None]}}


def test_a_list_leaf_that_is_not_json_is_rejected() -> None:
    """A non-serialisable leaf inside a list fails validation."""
    with pytest.raises(ValidationError):
        _request({"lines": [object()]})


def test_a_scalar_that_is_not_json_is_rejected() -> None:
    """A value that is neither scalar, mapping nor list fails validation."""
    with pytest.raises(ValidationError):
        _request({"when": object()})


def test_a_non_string_mapping_key_is_rejected() -> None:
    """A mapping key that is not a ``str`` is refused.

    JSON object keys are always strings, so this path is reachable only
    from a programmatic caller; the validator raises ``TypeError``, which
    Pydantic does not wrap.
    """
    with pytest.raises(TypeError):
        _request({"order": {1: "ord-1"}})

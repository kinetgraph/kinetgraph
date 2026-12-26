# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The PII redaction paths beyond level 1 (ADR-010 §2.5).

``collect_strings`` flattens a payload into ``(path, string)`` pairs and
``set_at_path`` writes a redacted string back; ``ner_redact`` runs the
extractor over each string and replaces the entities whose type is in
the label set. The tests drive the three shapes the walker must
survive -- nested mappings, lists, non-string leaves -- and the three
entity outcomes: none, matched by surface, matched by name.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from kntgraph.agents.tools.pii._level2 import collect_strings, ner_redact, set_at_path
from kntgraph.agents.tools.pii._tool import PiiRedactionTool


def _extractor(*entities: Any) -> Any:
    """An entity extractor that always returns ``entities``."""

    class _Extractor:
        async def extract(self, text: str) -> list[Any]:
            return list(entities)

    return _Extractor()


def test_collect_strings_walks_mappings_lists_and_skips_other_leaves() -> None:
    """Every string is collected with its path; non-strings contribute none."""
    out: list[tuple[list[Any], str]] = []

    collect_strings({"a": "x", "b": ["y", {"c": "z"}], "n": 7}, [], out)

    assert out == [(["a"], "x"), (["b", 0], "y"), (["b", 1, "c"], "z")]


def test_set_at_path_writes_through_a_nested_path() -> None:
    """A multi-segment path walks to the parent and replaces the leaf."""
    root: dict[str, Any] = {"a": {"b": "x"}}

    set_at_path(root, ["a", "b"], "y")

    assert root == {"a": {"b": "y"}}


@pytest.mark.asyncio
async def test_ner_redact_leaves_a_string_without_entities_untouched() -> None:
    """An extractor that finds nothing changes nothing."""
    payload = {"note": "nothing to see"}
    counts: dict[str, int] = {}

    await ner_redact(payload, counts, entity_extractor=_extractor(), labels=("org",))

    assert payload == {"note": "nothing to see"}
    assert counts == {}


@pytest.mark.asyncio
async def test_ner_redact_replaces_by_canonical_name_when_the_surface_is_absent() -> (
    None
):
    """A canonical name present in the text is replaced even without a surface."""
    payload = {"note": "ACME LTDA"}
    counts: dict[str, int] = {}
    entity = SimpleNamespace(type="org", name="ACME LTDA", surface="")

    await ner_redact(
        payload, counts, entity_extractor=_extractor(entity), labels=("org",)
    )

    assert payload == {"note": "<PII:org>"}
    assert counts == {"org": 1}


@pytest.mark.asyncio
async def test_ner_redact_keeps_a_string_when_neither_surface_nor_name_is_present() -> (
    None
):
    """An entity the text does not contain produces no replacement."""
    payload = {"note": "hello"}
    counts: dict[str, int] = {}
    entity = SimpleNamespace(type="org", name="ACME", surface="ACME S.A.")

    await ner_redact(
        payload, counts, entity_extractor=_extractor(entity), labels=("org",)
    )

    assert payload == {"note": "hello"}
    assert counts == {}


@pytest.mark.asyncio
async def test_level_3_runs_the_extractor_and_reports_the_level() -> None:
    """Level 3 is level 2's engine with the level flag preserved for audit."""
    tool = PiiRedactionTool(level=3, entity_extractor=_extractor())

    result = await tool.redact({"note": "hello"})

    assert result.level == 3
    assert result.redacted == {"note": "hello"}

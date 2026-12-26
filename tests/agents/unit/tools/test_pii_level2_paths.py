# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The PII redaction paths beyond level 1 (ADR-010 §2.5).

``collect_strings`` flattens a payload into ``(path, string)`` pairs and
``set_at_path`` writes a redacted string back; ``ner_redact`` runs the
extractor over each string and replaces the entities whose type is in
the label set. The tests drive the three shapes the walker must
survive -- nested mappings, lists, non-string leaves -- and the four
entity outcomes: none, filtered out by label, matched by surface,
matched by canonical name.
"""

from __future__ import annotations

import pytest

from kntgraph.agents.tools.pii._level2 import (
    Path,
    collect_strings,
    ner_redact,
    set_at_path,
)
from kntgraph.agents.tools.pii._patterns import PiiPayload
from kntgraph.agents.tools.pii._tool import PiiRedactionTool
from kntgraph.knowledge.extraction.base import Entity


class _FakeExtractor:
    """An entity extractor that always returns the entities it was built with."""

    def __init__(self, entities: tuple[Entity, ...]) -> None:
        self._entities = entities

    async def extract(self, text: str) -> list[Entity]:
        return list(self._entities)


def test_collect_strings_walks_mappings_lists_and_skips_other_leaves() -> None:
    """Every string is collected with its path; non-strings contribute none."""
    out: list[tuple[Path, str]] = []

    collect_strings({"a": "x", "b": ["y", {"c": "z"}], "n": 7}, [], out)

    assert out == [(["a"], "x"), (["b", 0], "y"), (["b", 1, "c"], "z")]


def test_set_at_path_writes_through_a_nested_path() -> None:
    """A multi-segment path walks to the parent and replaces the leaf."""
    root: PiiPayload = {"a": {"b": "x"}}

    set_at_path(root, ["a", "b"], "y")

    assert root == {"a": {"b": "y"}}


@pytest.mark.asyncio
async def test_ner_redact_leaves_a_string_without_entities_untouched() -> None:
    """An extractor that finds nothing changes nothing."""
    payload: PiiPayload = {"note": "nothing to see"}
    counts: dict[str, int] = {}

    await ner_redact(
        payload, counts, entity_extractor=_FakeExtractor(()), labels=("org",)
    )

    assert payload == {"note": "nothing to see"}
    assert counts == {}


@pytest.mark.asyncio
async def test_ner_redact_ignores_an_entity_outside_the_label_set() -> None:
    """A type the tenant did not ask for is not redacted."""
    payload: PiiPayload = {"note": "ACME S.A."}
    counts: dict[str, int] = {}
    entity = Entity(name="acme s.a.", type="product", surface="ACME S.A.")

    await ner_redact(
        payload,
        counts,
        entity_extractor=_FakeExtractor((entity,)),
        labels=("org",),
    )

    assert payload == {"note": "ACME S.A."}
    assert counts == {}


@pytest.mark.asyncio
async def test_ner_redact_replaces_the_surface_form_when_it_is_present() -> None:
    """The surface form is what the extractor saw, so it is what is replaced."""
    payload: PiiPayload = {"note": "ACME S.A. filed"}
    counts: dict[str, int] = {}
    entity = Entity(name="acme s.a.", type="org", surface="ACME S.A.")

    await ner_redact(
        payload,
        counts,
        entity_extractor=_FakeExtractor((entity,)),
        labels=("org",),
    )

    assert payload == {"note": "<PII:org> filed"}
    assert counts == {"org": 1}


@pytest.mark.asyncio
async def test_ner_redact_falls_back_to_the_canonical_name() -> None:
    """Without a surface, a canonical name present in the text is replaced."""
    payload: PiiPayload = {"note": "acme ltda"}
    counts: dict[str, int] = {}
    entity = Entity(name="acme ltda", type="org", surface="")

    await ner_redact(
        payload,
        counts,
        entity_extractor=_FakeExtractor((entity,)),
        labels=("org",),
    )

    assert payload == {"note": "<PII:org>"}
    assert counts == {"org": 1}


@pytest.mark.asyncio
async def test_ner_redact_keeps_a_string_when_neither_surface_nor_name_is_present() -> (
    None
):
    """An entity the text does not contain produces no replacement."""
    payload: PiiPayload = {"note": "hello"}
    counts: dict[str, int] = {}
    entity = Entity(name="acme", type="org", surface="ACME S.A.")

    await ner_redact(
        payload,
        counts,
        entity_extractor=_FakeExtractor((entity,)),
        labels=("org",),
    )

    assert payload == {"note": "hello"}
    assert counts == {}


@pytest.mark.asyncio
async def test_level_3_runs_the_extractor_and_reports_the_level() -> None:
    """Level 3 is level 2's engine with the level flag preserved for audit."""
    tool = PiiRedactionTool(level=3, entity_extractor=_FakeExtractor(()))

    result = await tool.redact({"note": "hello"})

    assert result.level == 3
    assert result.redacted == {"note": "hello"}

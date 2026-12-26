# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""``RedisAPIKeyVerifier.verify`` — the refusals before parsing (ADR-017 §3.2).

The verifier hashes the key, delegates the lookup to the injected
``APIKeyStorage`` and parses the binding. Three refusals happen before
any parsing: an empty key, a storage failure and a miss. A storage
failure is reported as ``forbidden`` so the client cannot tell a
missing binding from a storage outage.
"""

from __future__ import annotations

import json

import pytest

from kntgraph.api._auth._verifier import RedisAPIKeyVerifier
from kntgraph.core.result import Err, Ok
from kntgraph.infra.redis._errors import MemoryError as StorageError


class _Storage:
    """An ``APIKeyStorage`` that always returns the configured result."""

    def __init__(self, result: object) -> None:
        self._result = result
        self.lookups: list[str] = []

    async def lookup(self, digest: str) -> object:
        self.lookups.append(digest)
        return self._result


@pytest.mark.asyncio
async def test_empty_key_is_missing_and_skips_the_lookup() -> None:
    """An empty key is ``missing``; the storage is not consulted."""
    storage = _Storage(Ok(None))

    result = await RedisAPIKeyVerifier(storage).verify("")

    assert result.is_err()
    assert result.err_value().kind == "missing"
    assert storage.lookups == []


@pytest.mark.asyncio
async def test_storage_failure_is_forbidden() -> None:
    """A storage error is reported as ``forbidden``, not as a 500."""
    storage = _Storage(Err(StorageError("redis down")))

    result = await RedisAPIKeyVerifier(storage).verify("some-key")

    assert result.is_err()
    assert result.err_value().kind == "forbidden"
    assert len(storage.lookups) == 1


@pytest.mark.asyncio
async def test_unknown_key_is_forbidden() -> None:
    """A miss (``Ok(None)``) is ``forbidden``."""
    storage = _Storage(Ok(None))

    result = await RedisAPIKeyVerifier(storage).verify("some-key")

    assert result.is_err()
    assert result.err_value().kind == "forbidden"


@pytest.mark.asyncio
async def test_a_json_binding_yields_the_principal() -> None:
    """A JSON binding is parsed into the bound ``Principal``."""
    binding = json.dumps(
        {
            "agent_id": "tenant-a.agent-1",
            "role": "agent",
            "tenant_id": "tenant-a",
            "key_id": "k-1",
        }
    ).encode()
    storage = _Storage(Ok(binding))

    result = await RedisAPIKeyVerifier(storage).verify("some-key")

    assert result.is_ok()
    assert result.ok_value().agent_id == "tenant-a.agent-1"

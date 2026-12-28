# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""``PrincipalBindingMiddleware`` — the paths that skip the verifier (ADR-017 §3.3).

The middleware never raises on auth failure: a public path and a
request without ``X-API-Key`` both go straight to the route, with
``principal_ctx`` left unbound, and the route's ``Depends`` decides
whether that is a 401.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from kntgraph.api.middleware import PrincipalBindingMiddleware
from kntgraph.security import Principal, PrincipalLevel, principal_ctx


def _client(calls: list[str]) -> TestClient:
    """A two-route app behind the middleware; ``calls`` records verifier calls."""
    app = FastAPI()

    async def _verifier_for(api_key: str) -> Principal:
        calls.append(api_key)
        return Principal(
            agent_id="tenant-a.agent-1",
            level=PrincipalLevel.agent,
            tenant_id="tenant-a",
            key_id="k-1",
        )

    app.add_middleware(PrincipalBindingMiddleware, verifier_for=_verifier_for)

    @app.get("/healthz")
    async def _healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/protected")
    async def _protected() -> dict[str, str | None]:
        principal = principal_ctx.get()
        return {"agent_id": principal.agent_id if principal is not None else None}

    return TestClient(app)


def test_public_path_skips_the_verifier() -> None:
    """A public path is served without consulting the verifier."""
    calls: list[str] = []

    response = _client(calls).get("/healthz")

    assert response.status_code == 200
    assert calls == []


def test_request_without_an_api_key_leaves_the_principal_unbound() -> None:
    """No header: the verifier is not called and the route sees no principal."""
    calls: list[str] = []

    response = _client(calls).get("/protected")

    assert response.status_code == 200
    assert response.json() == {"agent_id": None}
    assert calls == []


def test_request_with_an_api_key_binds_the_principal() -> None:
    """A non-public path with a key calls the verifier and binds its principal."""
    calls: list[str] = []

    response = _client(calls).get("/protected", headers={"X-API-Key": "k-1"})

    assert response.status_code == 200
    assert response.json() == {"agent_id": "tenant-a.agent-1"}
    assert calls == ["k-1"]

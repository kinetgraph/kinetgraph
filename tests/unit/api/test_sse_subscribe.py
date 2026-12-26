# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""The SSE endpoint's wiring (ADR-065 §3.1 / §4.1).

``GET /agents/{agent_id}/events`` is the event-driven replacement for
the long-poll ``/status`` endpoint. The tests here pin what only the
HTTP layer can: the response headers, the principal binding and the
first frame reaching the client. The poll-and-yield semantics --
filters, idle batches, heartbeats, the ``subscribe`` and ``read``
paths -- are driven directly in ``test_sse_stream.py``.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")


def _build_app_with_log(log):
    """Build a FastAPI app wired to ``log`` with one bound API key."""
    from kntgraph.api import create_app
    from kntgraph.api.auth import AuthError
    from kntgraph.core.result import Err, Ok
    from kntgraph.security import Principal, PrincipalLevel

    from ._fake_worker_manager import build_fake_manager

    class _FakeVerifier:
        def __init__(self, bindings):
            self._bindings = bindings
            self._principals = {
                k: Principal(
                    agent_id=v,
                    level=PrincipalLevel.agent,
                    tenant_id=v.partition(".")[0] or v,
                    key_id="test",
                )
                for k, v in bindings.items()
            }

        async def verify(self, api_key):
            if not api_key:
                return Err(AuthError("missing", "X-API-Key required"))
            if api_key not in self._bindings:
                return Err(AuthError("forbidden", "key not recognised"))
            return Ok(self._principals[api_key])

    worker_manager = build_fake_manager()
    verifier = _FakeVerifier({"key-for-a1": "agent-1"})
    return create_app(
        log=log,  # type: ignore[arg-type]
        worker_manager=worker_manager,
        verifier=verifier,
    )


def _seed_events(log, agent_id: str, n: int) -> list:
    """Append ``n`` synthetic domain events with sequential ids."""
    from kntgraph.core.event import CorrelationContext, Event

    seeded = []
    for i in range(n):
        seeded.append(
            Event.domain_from(
                agent_id=agent_id,
                type=f"tool.fake.echo.step{i}",
                data={"i": i},
                correlation=CorrelationContext.new(
                    correlation_id=f"corr-{i}",  # type: ignore[arg-type]
                ),
                event_id=f"evt-{i:04d}",  # type: ignore[arg-type]
            )
        )
        log.events.append(seeded[-1])
    return seeded


class TestSseSubscribe:
    """End-to-end tests of the endpoint through ``TestClient.stream``."""

    def test_the_first_frame_reaches_the_client(self):
        """The endpoint streams the agent's events as SSE frames."""
        from fastapi.testclient import TestClient

        from ._fake_log import FakeEventLog

        log = FakeEventLog()
        client = TestClient(_build_app_with_log(log))
        _seed_events(log, "agent-1", 1)

        with client.stream(
            "GET",
            "/agents/agent-1/events",
            headers={"X-API-Key": "key-for-a1"},
        ) as r:
            assert r.status_code == 200
            first = next(r.iter_bytes())

        assert first.startswith(b"event: tool.fake.echo.step0\nid: evt-0000\n")

    def test_sse_response_uses_no_cache_headers(self):
        """``text/event-stream`` plus the headers that keep proxies from buffering."""
        from fastapi.testclient import TestClient

        from ._fake_log import FakeEventLog

        log = FakeEventLog()
        client = TestClient(_build_app_with_log(log))
        _seed_events(log, "agent-1", 1)

        with client.stream(
            "GET",
            "/agents/agent-1/events",
            headers={"X-API-Key": "key-for-a1"},
        ) as r:
            assert r.status_code == 200
            assert r.headers["content-type"].startswith("text/event-stream")
            assert r.headers["cache-control"] == "no-cache"
            assert r.headers["x-accel-buffering"] == "no"

    def test_sse_mismatched_agent_id_returns_403(self):
        """The endpoint enforces the principal-agent binding (ADR-017 §3.3)."""
        from fastapi.testclient import TestClient

        from ._fake_log import FakeEventLog

        log = FakeEventLog()
        client = TestClient(_build_app_with_log(log))

        with client.stream(
            "GET",
            "/agents/agent-2/events",
            headers={"X-API-Key": "key-for-a1"},
        ) as r:
            assert r.status_code == 403

    def test_legacy_status_endpoint_emits_deprecation_warning(self):
        """The legacy long-poll ``/status`` endpoint warns on each call.

        ADR-065 §5.1 deprecated it in favour of the SSE endpoint.
        """
        import warnings

        from fastapi.testclient import TestClient

        from ._fake_log import FakeEventLog

        log = FakeEventLog()
        client = TestClient(_build_app_with_log(log))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            r = client.get(
                "/agents/agent-1/events/some-pending-id/status",
                headers={"X-API-Key": "key-for-a1"},
            )
        assert r.status_code == 200
        deprecations = [w for w in caught if issubclass(w.category, DeprecationWarning)]
        assert deprecations, "expected DeprecationWarning"
        msg = str(deprecations[0].message)
        assert "/events/some-pending-id/status" in msg
        assert "SSE" in msg or "subscribe" in msg

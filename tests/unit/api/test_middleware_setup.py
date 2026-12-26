# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""``configure_middlewares`` installs each B4 middleware only when asked (ADR-065).

Rate limiting is always installed; CORS, trusted-host and HTTPS-redirect
are opt-in per deployment, and each factory returns ``None`` when its
setting is empty or false.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")

from kntgraph.api.intent_router import middleware_setup


class _App:
    """The ``RouterApp`` surface ``configure_middlewares`` uses."""

    def __init__(self) -> None:
        self.middlewares: list[type] = []

    def add_middleware(self, middleware_class: type, **kwargs: object) -> None:
        self.middlewares.append(middleware_class)


def _settings(**overrides: object) -> SimpleNamespace:
    """Settings with the middleware defaults, plus ``overrides``."""
    base = {
        "http_rate_limit_rpm": 60,
        "http_cors_allow_origins": "",
        "trusted_hosts": "",
        "https_redirect_enabled": False,
        "https_redirect_status": 308,
        "https_redirect_hsts_max_age": 0,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _configure(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> _App:
    """Run ``configure_middlewares`` against an app with the given settings."""
    monkeypatch.setattr(
        middleware_setup, "fresh_settings", lambda: _settings(**overrides)
    )
    app = _App()
    middleware_setup.configure_middlewares(app)
    return app


def test_only_rate_limiting_is_installed_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With every opt-in setting off, only the rate limiter is added."""
    app = _configure(monkeypatch)

    assert len(app.middlewares) == 1


def test_cors_is_installed_when_origins_are_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-empty allow-list installs the CORS middleware."""
    app = _configure(monkeypatch, http_cors_allow_origins="https://app.example.com")

    assert len(app.middlewares) == 2


def test_trusted_host_is_installed_when_hosts_are_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-empty host allow-list installs the trusted-host middleware."""
    app = _configure(monkeypatch, trusted_hosts="api.example.com")

    assert len(app.middlewares) == 2


def test_https_redirect_is_installed_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``https_redirect_enabled`` installs the redirect middleware."""
    app = _configure(monkeypatch, https_redirect_enabled=True)

    assert len(app.middlewares) == 2


def test_every_opt_in_installs_its_middleware(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All three opt-ins together add three middlewares to the rate limiter."""
    app = _configure(
        monkeypatch,
        http_cors_allow_origins="*",
        trusted_hosts="api.example.com",
        https_redirect_enabled=True,
    )

    assert len(app.middlewares) == 4

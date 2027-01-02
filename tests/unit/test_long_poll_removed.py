# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""The long-poll helper is decommissioned (ADR-065 §5.1, ADR-078).

``await_terminal_event`` existed for two consumers: the LLM dispatcher's
long-poll, which is gone, and the HTTP status endpoint, removed with the
deprecation it carried. The poll interval it defined moved to the SSE loop,
its only remaining user.
"""

from __future__ import annotations

import importlib

import pytest


def test_the_long_poll_module_is_gone() -> None:
    """No module may be left behind for a helper nothing calls."""
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("kntgraph.core.long_poll")

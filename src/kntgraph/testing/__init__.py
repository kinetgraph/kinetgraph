# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
kntgraph.testing -- shared test fixtures and helpers.

This package is part of the framework's testing surface.
Code here is consumed by both unit and integration tests
to avoid each test re-implementing common fakes.

Public surface:

  - ``embedding.FakeEmbeddingProvider`` — deterministic,
    dependency-free ``EmbeddingProvider`` for tests that
    need a vector-producing object without Ollama.
  - ``world_builder.AgentViewBuilder`` / ``WorldBuilder`` —
    fluent SUT builders that assemble a ``World`` (and its
    ``AgentView``s) without mocks, Redis, or fabricated
    ``Event`` envelopes. ``world_builder.run_system`` invokes
    a ``WorldSystem`` inside a correlation scope (ADR-037).
  - ``tools.SlowTool`` / ``tools.make_slow_tool`` — a tool
    that stays in flight until the test releases it or its
    budget ends, for deadline tests that need a request
    still running when the deadline fires.
"""

from .agent_harness import (
    AgentContractVerifier,
    AgentContractViolation,
)
from .clock import fixed_now
from .concordo_harness import (
    AdapterContractVerifier,
    AdapterContractViolation,
    ContractViolation,
    FSMContractVerifier,
    FSMContractViolation,
    SagaContractVerifier,
    SagaContractViolation,
)
from .embedding import FakeEmbeddingProvider
from .tools import SlowOutcome, SlowTool, make_slow_tool
from .world_builder import (
    AgentViewBuilder,
    WorldBuilder,
    assert_all_correlation_ids,
    assert_correlation_id,
    run_system,
)

__all__ = [
    "AdapterContractVerifier",
    "AdapterContractViolation",
    "AgentContractVerifier",
    "AgentContractViolation",
    "AgentViewBuilder",
    "ContractViolation",
    "FSMContractVerifier",
    "FSMContractViolation",
    "FakeEmbeddingProvider",
    "SagaContractVerifier",
    "SagaContractViolation",
    "SlowOutcome",
    "SlowTool",
    "WorldBuilder",
    "assert_all_correlation_ids",
    "assert_correlation_id",
    "fixed_now",
    "make_slow_tool",
    "run_system",
]

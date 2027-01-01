# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""The WeatherSagaConcordo -- the deliberative cycle of the weather context.

A WorkflowSaga Concordo walks its steps, dispatches the tools
the agent declared, and compensates in LIFO order when a step
fails. A step may carry a ``skip_when`` / ``proceed_when``
``Specification`` -- a pure rule that reads the same carrier the
state machine's guards read (ADR-072, ADR-088 §2.5).

The agent declaration references this instance directly -- the
runtime is derived from the declaration, never hand-wired.
"""

from kntgraph.concordos.saga import (
    WorkflowSagaConcordo,
    SagaConfig,
    SagaStepConfig,
)


WeatherSagaConcordo = WorkflowSagaConcordo(SagaConfig(
    name="WeatherSaga",
    saga_timeout_ms=300000,
    trigger_event="weather.requested",
    steps=(

        SagaStepConfig(
            name="fetch",
            tool_name="open_meteo_api",
        ),

    ),
))

# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""The pool deprecation's warning category is no longer public (ADR-078).

``PoolDeprecationWarning`` was kept for one more release (v0.20) so
downstream ``warnings.filterwarnings`` policies could detect the pool
deprecation. That release has shipped, so the name is gone from the public
surface. The warning itself continues under a private category while the
internal pool and the auto-promotion remain deprecated.
"""

from __future__ import annotations


def test_the_pool_warning_is_not_public() -> None:
    """The symbol is in neither package's public surface."""
    import kntgraph.tools as tools
    from kntgraph.tools import executors

    assert not hasattr(tools, "PoolDeprecationWarning"), (
        "kntgraph.tools still exports PoolDeprecationWarning; the symbol was "
        "kept only until v0.20"
    )
    assert "PoolDeprecationWarning" not in tools.__all__
    assert "PoolDeprecationWarning" not in executors.__all__

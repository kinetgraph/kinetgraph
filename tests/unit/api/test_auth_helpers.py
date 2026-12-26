# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""``api._auth._helpers`` — the pure helpers of the verifier pipeline."""

from __future__ import annotations

from kntgraph.api._auth._helpers import _decode, _digest


def test_decode_accepts_bytes() -> None:
    """Raw bytes are decoded as UTF-8."""
    assert _decode(b'{"agent_id": "a"}') == '{"agent_id": "a"}'


def test_decode_accepts_a_string() -> None:
    """A value that is already a string is passed through ``str``."""
    assert _decode("already-a-string") == "already-a-string"


def test_digest_is_the_sha256_hex_of_the_key() -> None:
    """The digest is stable and hex-encoded."""
    digest = _digest("some-key")

    assert len(digest) == 64
    assert digest == _digest("some-key")
    assert digest != _digest("other-key")

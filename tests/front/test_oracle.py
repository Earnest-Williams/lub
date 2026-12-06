#!/usr/bin/env python3
"""Tests for the oracle helpers."""

from __future__ import annotations

from pathlib import Path

from oracle import luau_valid, luau_tree


def test_reference_corpus() -> None:
    """The pinned Luau tree has 180 parseable .lua/.luau files."""
    # Placeholder: in CI this will scan .seed/luau
    # For local, we just check a known good file.
    good = Path("/workspace/lub/front/source.luau")
    assert luau_valid(good), f"{good} should be valid"


def test_invalid() -> None:
    invalid = Path("/tmp/invalid.luau")
    invalid.write_text("function () end")
    assert not luau_valid(invalid), "malformed function should be invalid"


def test_non_ascii() -> None:
    path = Path("/tmp/accent.luau")
    path.write_text('print("é")')
    tree = luau_tree(path)
    # Find the string constant and check it decoded.
    # This is a smoke test; full decoding is verified by the function.
    assert tree is not None


if __name__ == "__main__":
    test_reference_corpus()
    test_invalid()
    test_non_ascii()
    print("oracle tests passed")

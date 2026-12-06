#!/usr/bin/env python3
"""Check that literal mutations can touch bodies without touching delimiters."""

from __future__ import annotations

from random import Random

from mutate import literal_bytes, mutate


def main() -> None:
    source = b"--[==[abc]==]\nlocal x=[=[de]=]; return x"
    expected = {
        6: "long_comment",
        7: "long_comment",
        8: "long_comment",
        25: "long_string",
        26: "long_string",
    }
    for dialect in ("luau", "lua51"):
        assert literal_bytes(source, dialect) == expected
        rng = Random(72)
        selected = set()
        for _ in range(5000):
            kind, first, limit, changed = mutate(source, rng, dialect)
            if kind == "literal":
                assert first in expected and limit == first + 1
                assert len(changed) == 1 and changed != source[first:limit]
                selected.add((expected[first], changed))
        for kind in {"long_string", "long_comment"}:
            assert (kind, b"\0") in selected
            assert (kind, b"#") in selected
    print("Long-string and long-comment bodies cover NUL and hash edits")


if __name__ == "__main__":
    main()

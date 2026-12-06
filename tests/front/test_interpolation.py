#!/usr/bin/env python3
"""Check interpolation examples against the pinned reference parser."""

from pathlib import Path
from tempfile import TemporaryDirectory

from oracle import luau_tree, luau_valid
from test_oracle import value_at

EXAMPLES = (
    (b"`plain`", 0),
    (b"`a{1}b{2}c`", 2),
    (b"`a{({{{1}}})}b`", 1),
    (b"`a{`b{c}d`}e`", 1),
    (b'`a{f("`")}b`', 1),
    (b'`a{f("}")}b`', 1),
    (b"`a{-- }\n1}b`", 1),
    (b"`a{[[}]]}b`", 1),
    (rb"`\{x}\``", 0),
    (rb"`\u{E9}`", 0),
    (b"`a\\\r\nb`", 0),
    (b"`a\\z \n\t b`", 0),
    (b"`ab\ncd`", None),
    (b"`a\\`", None),
    (b"`a{", None),
    (b"`a{1", None),
    (b"`a{1}", None),
    (b"`a{{1}b`", None),
)


def test_interpolation() -> None:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "interpolation.luau"
        for source, holes in EXAMPLES:
            path.write_bytes(b"return " + source)
            assert luau_valid(path) == (holes is not None), source
            if holes is not None:
                tree = luau_tree(path)
                expression = "root.body.0.list.0"
                kind = "AstExprInterpString" if holes else "AstExprConstantString"
                assert value_at(tree, expression + ".type") == kind, source
                if holes:
                    assert value_at(tree, expression + ".expressions.length") == holes
    print(f"{len(EXAMPLES)} interpolation examples agree with pinned luau-ast")


if __name__ == "__main__":
    test_interpolation()

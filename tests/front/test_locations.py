#!/usr/bin/env python3
"""Check location conventions against the pin and reject perturbed spans."""

from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import cast

from compare import (
    LOCATIONS,
    Location,
    LocationComparison,
    Shape,
    dump_batch,
    lub,
    marked,
    reference,
    upstream,
    upstream_location_count,
)
from oracle import LUAU_AST, ROOT

CASES: dict[str, tuple[bytes, tuple[tuple[str, Location], ...]]] = {
    "block": (
        b"do -- gap\nend;\nif x then\nelseif y then\nelse\nend; -- trailing",
        (
            ("Block", ("0,0", "5,16")),
            ("Block", ("0,0", "1,4")),
            ("If", ("2,0", "5,4")),
            ("Block", ("2,9", "3,0")),
            ("If", ("3,0", "5,3")),
            ("Block", ("3,13", "4,0")),
            ("Block", ("4,4", "5,0")),
        ),
    ),
    "do": (b" do  end", (("Block", ("0,1", "0,5")),)),
    "method": (
        b'@native function f()\n  obj:go {field = "\xc3\xa9"};\nend;',
        (
            ("FunctionStat", ("0,8", "2,4")),
            ("Function", ("0,8", "2,3")),
            ("CallStat", ("1,2", "1,24")),
            ("Method", ("1,2", "1,23")),
            ("Field", ("1,2", "1,8")),
            ("String", ("1,10", "1,15")),
            ("String", ("1,18", "1,22")),
        ),
    ),
    "type_function_and_attributes": (
        b"type function f(t: U): R return t end;\n"
        b"export type function g<T>(t: T) return t end\n"
        b"local f = @native @checked function() return true end\n",
        (
            ("Function", ("0,5", "0,37")),
            ("Function", ("1,12", "1,44")),
            ("Function", ("2,27", "2,53")),
            ("Attribute", ("2,10", "2,17")),
            ("Attribute", ("2,18", "2,26")),
        ),
    ),
    "returns": (
        b"local function f(): (number) -- gap\n  return 1;\nend",
        (
            ("LocalFunctionStat", ("0,0", "2,3")),
            ("Block", ("0,28", "2,0")),
            ("Return", ("1,2", "1,11")),
        ),
    ),
    "type_ends": (
        b"type T = A???;\ntype F = () -> (A)?\nlocal q = x :: (A);\nreturn -x :: A??",
        (
            ("TypeAliasStat", ("0,0", "0,14")),
            ("TypeAliasStat", ("1,0", "1,18")),
            ("Local", ("2,0", "2,19")),
            ("AssertType", ("2,10", "2,17")),
            ("Return", ("3,0", "3,15")),
            ("Unary", ("3,7", "3,15")),
            ("AssertType", ("3,8", "3,15")),
        ),
    ),
    "cr": (b"local x=1\rreturn x\r", (("Return", ("1,0", "1,8")),)),
    "paired": (
        b'local x="\xc3\xa9"\n\rreturn x\r\n',
        (("String", ("0,8", "0,12")), ("Return", ("1,0", "1,8"))),
    ),
    "empty": (b"-- comment only", (("Block", ("0,0", "0,15")),)),
    "ifexpr": (
        b"return if a then b elseif c then d else e",
        (("IfExpr", ("0,7", "0,41")), ("IfExpr", ("0,19", "0,41"))),
    ),
}


def collect(value: object) -> list[tuple[str, Location]]:
    if not isinstance(value, tuple):
        return []
    if value[:1] == ("$location",):
        return [(value[2][0], cast(Location, value[1])), *collect(value[2])]
    return [entry for item in value for entry in collect(item)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interpreter", default=str(ROOT / ".seed/build/luau"))
    args = parser.parse_args()
    interpreter = args.interpreter
    if "/" in interpreter:
        interpreter = str(Path(interpreter).resolve())
    token = LOCATIONS.set(True)
    try:
        with TemporaryDirectory() as work:
            for name, (source, golden) in CASES.items():
                path = Path(work) / f"{name}.luau"
                path.write_bytes(source)
                (ours,) = dump_batch([path], interpreter, locations=True)
                assert not ours["diagnostics"] and not ours["violations"]
                assert ours["lossless"]
                actual, oracle = lub(ours["tree"]), reference(path, LUAU_AST)
                expected = upstream(oracle)
                check = LocationComparison(source)
                check.compare(actual, expected)
                assert check.nodes == upstream_location_count(oracle)
                seen = collect(actual)
                for entry in golden:
                    assert entry in seen, (name, entry, seen)
                assert actual[0] == "$location"
                payload = cast(Shape, actual[2])
                try:
                    LocationComparison(source).compare(
                        marked(payload, "999,0", "999,1"), expected
                    )
                except ValueError as exc:
                    assert "location" in str(exc), exc
                else:
                    raise AssertionError("incorrect span passed comparison")
    finally:
        LOCATIONS.reset(token)
    print(f"{len(CASES)} golden location cases and negative checks passed")


if __name__ == "__main__":
    main()

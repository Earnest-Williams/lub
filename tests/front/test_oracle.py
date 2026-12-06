#!/usr/bin/env python3
"""Check the pinned oracle, its corpus, and the P1 node-kind mapping."""

from __future__ import annotations

import argparse
import subprocess
from tempfile import TemporaryDirectory
from dataclasses import dataclass
from pathlib import Path

from oracle import (
    LUAU_AST,
    LUAU_REVISION,
    LUAU_SOURCE,
    lua51_valid,
    luau_mutation_valid,
    luau_tree,
    luau_valid,
    reference_files,
)

CORPUS = Path(__file__).with_name("corpus")
STAT = "root.body.0"
EXPR = STAT + ".list.0"
TYPE = STAT + ".value"


@dataclass(frozen=True)
class Case:
    fields: dict[str, object]
    valid: bool = True


def node(path: str, node_kind: str, **fields: object) -> Case:
    return Case(
        {path + ".type": node_kind, **{path + "." + k: v for k, v in fields.items()}}
    )


CASES = {
    "array_type": Case(
        {
            f"{TYPE}.type": "AstTypeTable",
            f"{TYPE}.indexer.indexType.name": "number",
            f"{TYPE}.indexer.resultType.name": "string",
        }
    ),
    "assign": node(STAT, "AstStatAssign"),
    "attribute": node(STAT + ".func.attributes.0", "AstAttr", name="native"),
    "attribute_checked": node(STAT + ".func.attributes.0", "AstAttr", name="checked"),
    "attribute_expression": node(
        STAT + ".values.0" + ".attributes.0", "AstAttr", name="native"
    ),
    "binary": node(EXPR, "AstExprBinary", op="Add"),
    "block": node(STAT + ".body", "AstStatBlock"),
    "break": node(STAT + ".body.body.0", "AstStatBreak"),
    "byte_location": Case(
        {
            EXPR + ".location": "1,7 - 1,11",
            STAT + ".list.1.location": "1,13 - 1,14",
        }
    ),
    "call": node(EXPR, "AstExprCall", self=False),
    "call_statement": node(STAT, "AstStatExpr"),
    "call_string": node(EXPR + ".args.0", "AstExprConstantString", value="x"),
    "call_table": node(EXPR + ".args.0", "AstExprTable"),
    "chunk": node("root", "AstStatBlock"),
    "compound_assign": node(STAT, "AstStatCompoundAssign", op="Add"),
    "continue": node(STAT + ".body.body.0", "AstStatContinue"),
    "do": node(STAT, "AstStatBlock"),
    "else": node(STAT + ".elsebody", "AstStatBlock"),
    "elseif": node(STAT + ".elsebody", "AstStatIf"),
    "empty": Case({"root.body.length": 1, STAT + ".type": "AstStatExpr"}),
    "error_expr": Case({EXPR + ".right.type": "AstExprError"}, valid=False),
    "error_statement": Case({STAT + ".type": "AstStatError"}, valid=False),
    "error_type": Case({TYPE + ".type": "AstTypeError"}, valid=False),
    "explicit_pack": node(TYPE + ".parameters.0", "AstTypePackExplicit"),
    "false": node(EXPR, "AstExprConstantBool", value=False),
    "field": node(EXPR, "AstExprIndexName", op="."),
    "function": node(STAT, "AstStatFunction"),
    "function_body": node(EXPR + ".body", "AstStatBlock"),
    "function_expr": node(EXPR, "AstExprFunction"),
    "function_type": node(TYPE, "AstTypeFunction"),
    "generic": Case(
        {
            EXPR + ".generics": [],
            EXPR + ".genericPacks": [],
            EXPR + ".varargAnnotation.type": "AstTypePackGeneric",
            EXPR + ".varargAnnotation.genericName": "U",
        }
    ),
    "generic_for": node(STAT, "AstStatForIn"),
    "generic_pack": node(
        TYPE + ".returnTypes.tailType", "AstTypePackGeneric", genericName="T"
    ),
    "if_expr": node(EXPR, "AstExprIfElse"),
    "ifstat": node(STAT, "AstStatIf"),
    "index": node(EXPR, "AstExprIndexExpr"),
    "interpolate": Case(
        {
            EXPR + ".type": "AstExprInterpString",
            EXPR + ".expressions.0.type": "AstExprCall",
        }
    ),
    "intersection": node(TYPE, "AstTypeIntersection"),
    "invalid_local": Case({STAT + ".type": "AstStatLocal"}, valid=False),
    "keyed_field": node(EXPR + ".items.0", "AstExprTableItem", kind="general"),
    "list_field": node(EXPR + ".items.0", "AstExprTableItem", kind="item"),
    "literal_backslash": node(EXPR, "AstExprConstantString", value=r"\uffffffc3"),
    "local": node(STAT, "AstStatLocal"),
    "local_function": node(STAT, "AstStatLocalFunction"),
    "lone_semicolon": Case({STAT + ".type": "AstStatError"}, valid=False),
    "long_string": node(
        EXPR, "AstExprConstantString", value="été".encode().decode("latin-1")
    ),
    "method_call": Case(
        {EXPR + ".type": "AstExprCall", EXPR + ".self": True, EXPR + ".func.op": ":"}
    ),
    "name": Case(
        {
            "root.body.1.list.0.type": "AstExprLocal",
            "root.body.1.list.1.type": "AstExprGlobal",
        }
    ),
    "named_field": node(EXPR + ".items.0", "AstExprTableItem", kind="record"),
    "nil": node(EXPR, "AstExprConstantNil"),
    "number": node(EXPR, "AstExprConstantNumber", value=42),
    "numeric_for": node(STAT, "AstStatFor"),
    "optional": Case(
        {
            TYPE + ".type": "AstTypeUnion",
            TYPE + ".types.length": 3,
            TYPE + ".types.0.type.name": "number",
            TYPE + ".types.1.name": "nil",
            TYPE + ".types.2.name": "string",
        }
    ),
    "param": node(EXPR + ".args.0", "AstLocal", name="arg"),
    "paren": node(EXPR, "AstExprGroup"),
    "paren_type": node(TYPE + ".type", "AstTypeReference", name="number"),
    "repeat": node(STAT, "AstStatRepeat"),
    "shebang": node(EXPR, "AstExprConstantNumber", value=1),
    "type_function": node(STAT, "AstExprFunction", debugname="f"),
    "return": node(STAT, "AstStatReturn"),
    "singleton_false": node(TYPE, "AstTypeSingletonBool", value=False),
    "singleton_string": node(TYPE, "AstTypeSingletonString", value="yes"),
    "singleton_true": node(TYPE, "AstTypeSingletonBool", value=True),
    "string": node(EXPR, "AstExprConstantString", value="\xc3\xa9"),
    "table": node(EXPR, "AstExprTable"),
    "table_type": node(TYPE, "AstTypeTable"),
    "true": node(EXPR, "AstExprConstantBool", value=True),
    "type_alias": node(STAT, "AstStatTypeAlias", exported=True),
    "type_assertion": node(EXPR, "AstExprTypeAssertion"),
    "type_list": node(TYPE + ".returnTypes", "AstTypeList"),
    "type_reference": node(TYPE, "AstTypeReference", prefix="module", name="Box"),
    "typeof": node(TYPE, "AstTypeTypeof"),
    "unary": node(EXPR, "AstExprUnary"),
    "union": node(TYPE, "AstTypeUnion"),
    "vararg": node(EXPR + ".expr.body.body.0.list.0", "AstExprVarargs"),
    "variadic_type": node(TYPE + ".argTypes.tailType", "AstTypePackVariadic"),
    "while": node(STAT, "AstStatWhile"),
}


def value_at(value: object, path: str) -> object:
    for key in path.split("."):
        if isinstance(value, dict):
            value = value[key]
        elif isinstance(value, list):
            value = len(value) if key == "length" else value[int(key)]
        else:
            raise AssertionError(f"{path}: cannot select {key!r} from {value!r}")
    return value


def verified_reference_paths(luau_source: Path = LUAU_SOURCE) -> list[Path]:
    pin = subprocess.run(
        ["git", "-C", str(luau_source), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert pin.stdout.strip() == LUAU_REVISION, pin.stdout
    paths = reference_files(luau_source)
    assert len(paths) == 180, f"expected 180 pinned source files, found {len(paths)}"
    return paths


def test_reference_corpus(
    luau_source: Path = LUAU_SOURCE, binary: Path = LUAU_AST
) -> None:
    paths = verified_reference_paths(luau_source)
    invalid = [
        str(path.relative_to(luau_source))
        for path in paths
        if not luau_valid(path, binary)
    ]
    assert not invalid, f"pinned corpus unexpectedly rejected: {invalid}"
    print(f"Luau {LUAU_REVISION}: {len(paths)}/{len(paths)} reference files accepted")


def test_node_mapping(binary: Path = LUAU_AST) -> None:
    paths = {path.stem: path for path in CORPUS.glob("*.luau")}
    assert paths.keys() == CASES.keys(), (
        f"fixtures without checks: {sorted(paths.keys() - CASES.keys())}; "
        f"checks without fixtures: {sorted(CASES.keys() - paths.keys())}"
    )
    rejected = 0
    for name, case in CASES.items():
        path = paths[name]
        assert luau_valid(path, binary) == case.valid, name
        rejected += not case.valid
        tree = luau_tree(path, binary)
        for selector, expected in case.fields.items():
            actual = value_at(tree, selector)
            assert (
                type(actual) is type(expected) and actual == expected
            ), f"{name} {selector}: expected {expected!r}, got {actual!r}"
    assert rejected == 5, rejected
    print(
        f"{len(CASES)} Luau mapping fixtures matched "
        f"({len(CASES) - rejected} accepted; {rejected} rejected with recovered trees)"
    )


def test_lua51() -> None:
    valid = lua51_valid(CORPUS / "call.luau")
    if valid is None:
        print("Lua 5.1 oracle not run: luac5.1 is not installed")
        return
    assert valid
    assert lua51_valid(CORPUS / "compound_assign.luau") is False
    print("Lua 5.1 oracle: 2/2 (ordinary call accepted, compound assignment refused)")


def test_mutation_error_limit(binary: Path) -> None:
    with TemporaryDirectory() as work:
        path = Path(work) / "error-limit.luau"
        path.write_bytes(b")\n" * 110)
        assert luau_mutation_valid(path, binary) == (False, True)
        try:
            luau_tree(path, binary)
        except RuntimeError as err:
            assert "Reached error limit (100)" in str(err)
        else:
            raise AssertionError("an invalid AST dump must not become a tree verdict")
    print("Pinned error-limit rejection verified without accepting a crashed AST dump")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--luau-source", type=Path, default=LUAU_SOURCE)
    parser.add_argument("--luau-ast", type=Path, default=LUAU_AST)
    args = parser.parse_args()
    test_reference_corpus(args.luau_source, args.luau_ast)
    test_node_mapping(args.luau_ast)
    test_mutation_error_limit(args.luau_ast)
    test_lua51()


if __name__ == "__main__":
    main()

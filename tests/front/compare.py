#!/usr/bin/env python3
"""Compare semantic syntax shapes with the pinned Luau AST oracle."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from contextvars import ContextVar
import re
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from typing import Any, Callable, cast

from oracle import (
    LUAU_AST,
    LUAU_SOURCE,
    LUAU_ORACLE_NESTING_LIMIT,
    ROOT,
    luau_tree,
    luau_valid,
    reference_files,
)
from roundtrip import literal
from test_oracle import verified_reference_paths

Ast = dict[str, Any]
Shape = tuple[object, ...]
OP = dict(
    zip(
        "Add Sub Mul Div FloorDiv Mod Pow Concat CompareNe CompareEq CompareLt CompareLe CompareGt CompareGe And Or Not Minus Len".split(),
        "+ - * / // % ^ .. ~= == < <= > >= and or not - #".split(),
        strict=True,
    )
)


Location = tuple[str, str]
LOCATIONS: ContextVar[bool] = ContextVar("locations", default=False)


def marked(shape: Shape, first: str, limit: str) -> Shape:
    return ("$location", (first, limit), shape)


def oracle_mark(n: Ast, shape: Shape) -> Shape:
    if LOCATIONS.get():
        first, limit = n["location"].split(" - ")
        return marked(shape, first, limit)
    return shape


def type_limit(n: Ast) -> str:
    k = n["kind"]
    if k == "GroupedType":
        return type_limit(field(n, "inner"))
    if k in {"UnionType", "IntersectionType"}:
        return type_limit(fields(n, "items")[-1])
    if k == "VariadicTypePack":
        return type_limit(field(n, "annotation"))
    if k == "FunctionType":
        returns = field(n, "returns")
        items = fields(returns, "items")
        if len(items) == 1 and returns["children"][0].get("text") != "(":
            first = items[0]
            if first["kind"] == "GroupedType":
                return cast(str, first["limit"])
            if first["kind"] in {"UnionType", "IntersectionType"}:
                initial = fields(first, "items")[0]
                if first["children"][0].get("kind") == "GroupedType":
                    return cast(str, initial["limit"])
            return type_limit(first)
        return cast(str, returns["limit"])
    return cast(str, n["limit"])


def projected_limit(n: Ast) -> str:
    k = n["kind"]
    if k == "TypeAssertionExpr":
        return type_limit(field(n, "annotation"))
    if k == "TypeAliasStat":
        return type_limit(field(n, "value"))
    child_by_kind = {
        "BinaryExpr": "right",
        "UnaryExpr": "inner",
        "IfExpr": "no",
        "RepeatStat": "condition",
        "CompoundAssignStat": "value",
    }
    if k in child_by_kind:
        return projected_limit(field(n, child_by_kind[k]))
    if k in {"AssignStat", "LocalStat", "ReturnStat"}:
        items = fields(n, "values")
        if items:
            return projected_limit(items[-1])
    return cast(str, n["limit"])


def lub_mark(n: Ast, shape: Shape, *, statement: bool = False) -> Shape:
    if not LOCATIONS.get():
        return shape
    first, limit = n["first"], projected_limit(n)
    if n["kind"] == "FunctionExpr":
        first = function_start(n)
    if statement:
        limit = n.get("semiLimit", limit)
        if n["kind"] in {"FunctionStat", "LocalFunctionStat"}:
            first = function_start(n)
        if n["kind"] == "DoStat" and "semiLimit" not in n:
            limit = field(n, "body")["blockLimit"]
    return marked(shape, first, limit)


def function_start(n: Ast) -> str:
    return cast(
        str,
        next(t for t in n["children"] if t.get("text") in {"local", "function"})[
            "first"
        ],
    )


def upstream_position_converter(data: bytes) -> Callable[[str], str]:
    if b"\r" not in data:
        return lambda text: text
    upstream_starts = [0, *(m.end() for m in re.finditer(rb"\n", data))]
    source_starts = [0, *(m.end() for m in re.finditer(rb"\r\n|\n\r|\r|\n", data))]

    def point(text: str) -> str:
        line, column = (int(term) for term in text.split(","))
        offset = upstream_starts[line] + column
        new_line = bisect_right(source_starts, offset) - 1
        return f"{new_line},{offset - source_starts[new_line]}"

    return point


class LocationComparison:
    def __init__(self, data: bytes):
        self.nodes = 0
        self.convert = upstream_position_converter(data)

    def compare(self, actual: object, expected: object, path: str = "root") -> None:
        if isinstance(actual, tuple) and isinstance(expected, tuple):
            if actual[:1] == ("$location",) or expected[:1] == ("$location",):
                if actual[:1] != expected[:1]:
                    raise ValueError(f"{path}: one side lacks a node location")
                self.nodes += 1
                begin, end = cast(Location, expected[1])
                want = self.convert(begin), self.convert(end)
                if actual[1] != want:
                    name = actual[2][0]
                    raise ValueError(f"{path} {name}: location {actual[1]} != {want}")
                self.compare(actual[2], expected[2], path)
                return
            if len(actual) == len(expected):
                for i, (ours, theirs) in enumerate(zip(actual, expected, strict=True)):
                    self.compare(ours, theirs, f"{path}.{i}")
                return
        if actual != expected:
            raise ValueError(f"{path}: actual={actual!r}; expected={expected!r}")


def upstream_location_count(value: object) -> int:
    if isinstance(value, list):
        return sum(upstream_location_count(item) for item in value)
    if not isinstance(value, dict):
        return 0
    kind = value.get("type")
    count = int(
        isinstance(kind, str)
        and (kind.startswith(("AstExpr", "AstStat")) or kind == "AstAttr")
        and "location" in value
    )
    return count + sum(
        upstream_location_count(child)
        for key, child in value.items()
        if not (kind == "AstExprLocal" and key == "local")
        and not (kind == "AstTypeList" and key == "tailType" and duplicate_tail(value))
    )


def string_value(s: str) -> str:
    if s.startswith("["):
        level = s.index("[", 1) + 1
        body = s[level:-level]
        if body.startswith("\r\n"):
            body = body[2:]
        elif body.startswith("\n"):
            body = body[1:]
        return body.replace("\r\n", "\n")
    return unescape(s[1:-1])


def unescape(s: str) -> str:
    result: list[str] = []
    i = 0
    escapes = dict(zip("abfnrtv", "\a\b\f\n\r\t\v", strict=True))
    while i < len(s):
        ch = s[i]
        i += 1
        if ch != "\\":
            result.append(ch)
            continue
        ch = s[i]
        i += 1
        if ch == "z":
            while i < len(s) and s[i] in " \t\r\n\v\f":
                i += 1
        elif ch == "x":
            result.append(chr(int(s[i : i + 2], 16)))
            i += 2
        elif ch == "u":
            stop = s.index("}", i)
            result.append(
                chr(int(s[i + 1 : stop], 16))
                .encode(errors="surrogatepass")
                .decode("latin-1")
            )
            i = stop + 1
        elif ch in "0123456789":
            start = i - 1
            while i < min(len(s), start + 3) and s[i] in "0123456789":
                i += 1
            result.append(chr(int(s[start:i])))
        elif ch in "\r\n":
            if ch == "\r" and i < len(s) and s[i] == "\n":
                i += 1
            result.append("\n")
        else:
            result.append(escapes.get(ch, ch))
    return "".join(result)


def num(s: str) -> float:
    s = s.replace("_", "").lower()
    if s.startswith("0x"):
        return float.fromhex(s)
    if s.startswith("0b"):
        return float(int(s[2:], 2))
    return float(s)


def field(n: Ast, k: str) -> Ast:
    return cast(Ast, n["children"][n["fields"][k] - 1])


def optional(n: Ast, k: str) -> Ast | None:
    return field(n, k) if k in n["fields"] else None


def fields(n: Ast, k: str) -> list[Ast]:
    return [n["children"][i - 1] for i in n["fields"][k]]


def txt(n: Ast) -> str:
    return cast(str, n["text"])


def duplicate_tail(n: Ast) -> bool:
    types, tail = n["types"], n.get("tailType")
    return (
        len(types) == 1
        and types[0].get("type") == "AstTypeFunction"
        and tail is not None
        and types[0]["argTypes"].get("tailType") == tail
    )


def ast_list(n: Ast) -> tuple[Shape | None, ...]:
    types, tail = n["types"], n.get("tailType")
    return tuple(ast_type(t) for t in types) + (
        (ast_type(tail),) if tail and not duplicate_tail(n) else ()
    )


def lub_list(n: Ast) -> tuple[Shape | None, ...]:
    return tuple(lub_type(t) for t in fields(n, "items"))


def lub_defaults(n: Ast) -> tuple[object, ...]:
    generic = optional(n, "generics")
    entries = fields(generic, "parameters") if generic else []
    return tuple(
        tuple(
            lub_type(default)
            for entry in entries
            if bool(optional(entry, "dots")) == pack
            and (default := optional(entry, "default"))
        )
        for pack in (False, True)
    )


def ast_type(n: Ast | None) -> Shape | None:
    if n is None:
        return None
    k = n["type"]
    if isinstance(k, dict):
        return ("GroupType", ast_type(k))
    if k == "AstTypeReference":
        return (
            "Type",
            n.get("prefix"),
            n["name"],
            tuple(ast_type(t) for t in n["parameters"]),
        )
    if k == "AstTypePackGeneric":
        return ("Pack", n["genericName"])
    if k == "AstTypePackVariadic":
        return ("Variadic", ast_type(n["variadicType"]))
    if k == "AstTypePackExplicit":
        return ("ExplicitPack", ast_list(n["typeList"]))
    if k in {"AstTypeUnion", "AstTypeIntersection"}:
        return (k.removeprefix("AstType"), tuple(ast_type(t) for t in n["types"]))
    if k == "AstTypeTypeof":
        return ("Typeof", upstream(n["expr"]))
    if k in {"AstTypeSingletonBool", "AstTypeSingletonString"}:
        return ("Singleton", n["value"])
    if k == "AstTypeFunction":
        args = ast_list(n["argTypes"])
        names = n["argNames"]
        return (
            "FunctionType",
            tuple(
                (names[i]["name"] if i < len(names) and names[i] else None, t)
                for i, t in enumerate(args)
            ),
            ast_list(n["returnTypes"]),
        )
    if k == "AstTypeTable":
        indexer = n.get("indexer")
        return (
            "TableType",
            tuple((p["name"], ast_type(p["propType"])) for p in n["props"]),
            (
                (ast_type(indexer["indexType"]), ast_type(indexer["resultType"]))
                if indexer
                else None
            ),
        )
    raise ValueError(f"unsupported oracle type: {k}")


def lub_type(n: Ast | None) -> Shape | None:
    if n is None:
        return None
    k = n["kind"]
    if k == "TypeReference":
        prefix = optional(n, "prefix")
        return (
            "Type",
            txt(prefix) if prefix else None,
            txt(field(n, "name")),
            (
                tuple(lub_type(t) for t in fields(n, "arguments"))
                if "arguments" in n["fields"]
                else ()
            ),
        )
    if k == "GenericTypePack":
        return ("Pack", txt(field(n, "name")))
    if k == "VariadicTypePack":
        return ("Variadic", lub_type(field(n, "annotation")))
    if k == "TypePack":
        return ("ExplicitPack", lub_list(n))
    if k == "GroupedType":
        return ("GroupType", lub_type(field(n, "inner")))
    if k in {"UnionType", "IntersectionType"}:
        return (
            k.removesuffix("Type"),
            tuple(
                lub_type(t) if "fields" in t else ("Type", None, "nil", ())
                for t in fields(n, "items")
            ),
        )
    if k == "TypeofType":
        return ("Typeof", lub(field(n, "value")))
    if k == "SingletonType":
        literal = txt(field(n, "literal"))
        return (
            "Singleton",
            (
                literal == "true"
                if literal in {"true", "false"}
                else string_value(literal)
            ),
        )
    if k == "FunctionType":
        return (
            "FunctionType",
            tuple(
                (
                    (txt(field(t, "name")), lub_type(field(t, "annotation")))
                    if t["kind"] == "NamedType"
                    else (None, lub_type(t))
                )
                for t in fields(n, "args")
            ),
            lub_list(field(n, "returns")),
        )
    if k == "TableType":
        indexer = optional(n, "indexer")
        array = optional(n, "array")
        return (
            "TableType",
            tuple(
                (
                    (
                        string_value(txt(name))
                        if name["kind"] != "identifier"
                        else txt(name)
                    ),
                    lub_type(field(p, "value")),
                )
                for p in fields(n, "props")
                for name in (field(p, "name"),)
            ),
            (
                (lub_type(field(indexer, "key")), lub_type(field(indexer, "value")))
                if indexer
                else (
                    (("Type", None, "number", ()), lub_type(field(array, "value")))
                    if array
                    else None
                )
            ),
        )
    raise ValueError(f"unsupported Lub type: {k}")


def lub_block(n: Ast, *, location: bool = True) -> Shape:
    shape = (
        "Block",
        *(
            lub(child)
            for child in n["children"]
            if "fields" in child and child["kind"] != "EmptyStat"
        ),
    )
    if location and LOCATIONS.get():
        return marked(shape, n["blockFirst"], n["blockLimit"])
    return shape


def upstream_block(n: Ast) -> Shape:
    return oracle_mark(
        n,
        (
            "Block",
            *(
                (
                    ("TypeFunctionStat", child["debugname"], upstream(child))
                    if child["type"] == "AstExprFunction"
                    else upstream(child)
                )
                for child in n["body"]
            ),
        ),
    )


def lub_func(n: Ast) -> Shape:
    vararg = optional(n, "vararg")
    returns = optional(n, "returns")
    return (
        "Function",
        tuple(
            (txt(field(p, "name")), lub_type(optional(p, "annotation")))
            for p in fields(n, "args")
        ),
        bool(vararg),
        lub_type(optional(vararg, "annotation")) if vararg else None,
        lub_list(returns) if returns else None,
        lub_block(field(n, "body")),
    )


def upstream_func(n: Ast) -> Shape:
    returns = n.get("returnAnnotation")
    return (
        "Function",
        tuple((a["name"], ast_type(a.get("luauType"))) for a in n["args"]),
        n["vararg"],
        ast_type(n.get("varargAnnotation")),
        ast_list(returns) if returns else None,
        upstream_block(n["body"]),
    )


def lub_binding(n: Ast) -> Shape:
    return ("Binding", txt(field(n, "name")), lub_type(optional(n, "annotation")))


def upstream_binding(n: Ast) -> Shape:
    return ("Binding", n["name"], ast_type(n.get("luauType")))


def lub_if(n: Ast) -> Shape:
    after = optional(n, "otherwise")
    tail = lub_block(field(after, "body")) if after else None
    for clause in reversed(fields(n, "clauses")):
        tail = (
            "If",
            lub(field(clause, "condition")),
            lub_block(field(clause, "body")),
            tail,
        )
        if LOCATIONS.get():
            tail = marked(tail, clause["first"], n["limit"])
    return ("If", lub(field(n, "condition")), lub_block(field(n, "yes")), tail)


def lub(n: Ast) -> Shape:
    shape = lub_shape(n)
    k = n["kind"]
    if k == "TypeFunctionStat":
        return shape
    if k.endswith("Stat"):
        return lub_mark(n, shape, statement=True)
    return lub_mark(n, shape) if k.endswith("Expr") else shape


def lub_attributes(n: Ast) -> Shape:
    return tuple(
        lub_mark(a, ("Attribute", txt(field(a, "name"))))
        for a in fields(n, "attributes")
    )


def upstream_attributes(n: Ast) -> Shape:
    return tuple(oracle_mark(a, ("Attribute", a["name"])) for a in n["attributes"])


def lub_shape(n: Ast) -> Shape:
    k = n["kind"]
    if k in {"NilExpr", "TrueExpr", "FalseExpr", "VarargExpr"}:
        return (k,)
    if k == "NameExpr":
        return ("Name", txt(field(n, "token")))
    if k == "NumberExpr":
        return ("Number", num(txt(field(n, "token"))))
    if k == "StringExpr":
        return ("String", string_value(txt(field(n, "token"))))
    if k == "InterpStringExpr":
        return (
            "Interp",
            tuple(unescape(txt(t)[1:-1]) for t in fields(n, "segments")),
            tuple(lub(v) for v in fields(n, "expressions")),
        )
    if k == "ParenExpr":
        return ("Group", lub(field(n, "inner")))
    if k == "UnaryExpr":
        return ("Unary", txt(field(n, "op")), lub(field(n, "inner")))
    if k == "BinaryExpr":
        return (
            "Binary",
            txt(field(n, "op")),
            lub(field(n, "left")),
            lub(field(n, "right")),
        )
    if k == "FieldExpr":
        return ("Field", lub(field(n, "base")), txt(field(n, "name")))
    if k == "IndexExpr":
        return ("Index", lub(field(n, "base")), lub(field(n, "index")))
    if k in {"CallExpr", "MethodCallExpr"}:
        base = lub(field(n, "base"))
        args = tuple(lub(a) for a in fields(n, "args"))
        if k == "MethodCallExpr":
            name = field(n, "name")
            receiver: Shape = ("Field", base, txt(name))
            if LOCATIONS.get():
                receiver = marked(receiver, n["first"], name["limit"])
            return ("Method", receiver, args)
        return ("Call", base, args)
    if k == "FunctionExpr":
        return (
            *lub_func(field(n, "body")),
            lub_attributes(n),
        )
    if k == "IfExpr":
        return ("IfExpr", *(lub(field(n, key)) for key in ("condition", "yes", "no")))
    if k == "TableExpr":
        return ("Table", *(lub(item) for item in fields(n, "fields")))
    if k == "ListField":
        return ("Item", lub(field(n, "value")))
    if k == "NamedField":
        key = field(n, "key")
        return ("Record", lub_mark(key, ("String", txt(key))), lub(field(n, "value")))
    if k == "KeyedField":
        return ("General", lub(field(n, "key")), lub(field(n, "value")))
    if k == "TypeAssertionExpr":
        return ("AssertType", lub(field(n, "inner")), lub_type(field(n, "annotation")))
    if k == "ReturnStat":
        return ("Return", *(lub(v) for v in fields(n, "values")))
    if k == "LocalStat":
        return (
            "Local",
            tuple(lub_binding(v) for v in fields(n, "names")),
            tuple(lub(v) for v in fields(n, "values")),
        )
    if k == "AssignStat":
        return (
            "Assign",
            tuple(lub(v) for v in fields(n, "targets")),
            tuple(lub(v) for v in fields(n, "values")),
        )
    if k == "CompoundAssignStat":
        return (
            "Compound",
            txt(field(n, "op"))[:-1],
            lub(field(n, "target")),
            lub(field(n, "value")),
        )
    if k == "CallStat":
        return ("CallStat", lub(field(n, "call")))
    if k == "DoStat":
        return lub_block(field(n, "body"), location=False)
    if k in {"WhileStat", "RepeatStat"}:
        return (k, lub(field(n, "condition")), lub_block(field(n, "body")))
    if k == "IfStat":
        return lub_if(n)
    if k == "NumericForStat":
        step = optional(n, "step")
        return (
            "NumericFor",
            lub_binding(field(n, "name")),
            lub(field(n, "start")),
            lub(field(n, "finish")),
            lub(step) if step else None,
            lub_block(field(n, "body")),
        )
    if k == "GenericForStat":
        return (
            "GenericFor",
            tuple(lub_binding(v) for v in fields(n, "names")),
            tuple(lub(v) for v in fields(n, "values")),
            lub_block(field(n, "body")),
        )
    if k in {"FunctionStat", "LocalFunctionStat"}:
        name = field(n, "name")
        attrs = lub_attributes(n)
        func = lub_func(field(n, "body"))
        if LOCATIONS.get():
            func = marked(func, function_start(n), n["limit"])
        return (
            k,
            txt(name) if k == "LocalFunctionStat" else lub(name),
            optional(n, "method") is not None,
            attrs,
            func,
        )
    if k == "TypeFunctionStat":
        func = (*lub_func(field(n, "body")), ())
        func = marked(func, function_start(n), n["limit"]) if LOCATIONS.get() else func
        return (k, txt(field(n, "name")), func)
    if k == "TypeAliasStat":
        return (
            k,
            txt(field(n, "name")),
            bool(optional(n, "exported")),
            lub_defaults(n),
            lub_type(field(n, "value")),
        )
    if k in {"BreakStat", "ContinueStat"}:
        return (k,)
    if k in {"Chunk", "Block"}:
        return lub_block(n)
    raise ValueError(f"unexpected Lub node {k}")


def upstream(n: Ast) -> Shape:
    shape = upstream_shape(n)
    k = n["type"]
    if k.startswith(("AstExpr", "AstStat")) and k not in {
        "AstExprTableItem",
        "AstStatBlock",
    }:
        return oracle_mark(n, shape)
    return shape


def upstream_shape(n: Ast) -> Shape:
    k = n["type"]
    if k == "AstExprConstantNil":
        return ("NilExpr",)
    if k == "AstExprConstantBool":
        return ("TrueExpr" if n["value"] else "FalseExpr",)
    if k == "AstExprVarargs":
        return ("VarargExpr",)
    if k == "AstExprLocal":
        return ("Name", n["local"]["name"])
    if k == "AstExprGlobal":
        return ("Name", n["global"])
    if k == "AstExprConstantNumber":
        return ("Number", n["value"])
    if k == "AstExprConstantString":
        return ("String", n["value"])
    if k == "AstExprInterpString":
        return (
            "Interp",
            tuple(n["strings"]),
            tuple(upstream(v) for v in n["expressions"]),
        )
    if k == "AstExprGroup":
        return ("Group", upstream(n["expr"]))
    if k == "AstExprUnary":
        return ("Unary", OP[n["op"]], upstream(n["expr"]))
    if k == "AstExprBinary":
        return ("Binary", OP[n["op"]], upstream(n["left"]), upstream(n["right"]))
    if k == "AstExprIndexName":
        return ("Field", upstream(n["expr"]), n["index"])
    if k == "AstExprIndexExpr":
        return ("Index", upstream(n["expr"]), upstream(n["index"]))
    if k == "AstExprCall":
        args = tuple(upstream(a) for a in n["args"])
        if n["self"]:
            return ("Method", upstream(n["func"]), args)
        return ("Call", upstream(n["func"]), args)
    if k == "AstExprFunction":
        return (*upstream_func(n), upstream_attributes(n))
    if k == "AstExprIfElse":
        return (
            "IfExpr",
            *(upstream(n[key]) for key in ("condition", "trueExpr", "falseExpr")),
        )
    if k == "AstExprTable":
        return ("Table", *(upstream(item) for item in n["items"]))
    if k == "AstExprTableItem":
        value = upstream(n["value"])
        if n["kind"] == "item":
            return ("Item", value)
        if n["kind"] == "record":
            return ("Record", upstream(n["key"]), value)
        return ("General", upstream(n["key"]), value)
    if k == "AstExprTypeAssertion":
        return ("AssertType", upstream(n["expr"]), ast_type(n["annotation"]))
    if k == "AstStatReturn":
        return ("Return", *(upstream(v) for v in n["list"]))
    if k == "AstStatLocal":
        return (
            "Local",
            tuple(upstream_binding(v) for v in n["vars"]),
            tuple(upstream(v) for v in n["values"]),
        )
    if k == "AstStatAssign":
        return (
            "Assign",
            tuple(upstream(v) for v in n["vars"]),
            tuple(upstream(v) for v in n["values"]),
        )
    if k == "AstStatCompoundAssign":
        return ("Compound", OP[n["op"]], upstream(n["var"]), upstream(n["value"]))
    if k == "AstStatExpr":
        return ("CallStat", upstream(n["expr"]))
    if k in {"AstStatWhile", "AstStatRepeat"}:
        return (
            k.removeprefix("AstStat") + "Stat",
            upstream(n["condition"]),
            upstream_block(n["body"]),
        )
    if k == "AstStatIf":
        return (
            "If",
            upstream(n["condition"]),
            upstream_block(n["thenbody"]),
            upstream(n["elsebody"]) if n.get("elsebody") else None,
        )
    if k == "AstStatFor":
        return (
            "NumericFor",
            upstream_binding(n["var"]),
            upstream(n["from"]),
            upstream(n["to"]),
            upstream(n["step"]) if n.get("step") else None,
            upstream_block(n["body"]),
        )
    if k == "AstStatForIn":
        return (
            "GenericFor",
            tuple(upstream_binding(v) for v in n["vars"]),
            tuple(upstream(v) for v in n["values"]),
            upstream_block(n["body"]),
        )
    if k in {"AstStatFunction", "AstStatLocalFunction"}:
        local = k == "AstStatLocalFunction"
        name, func = n["name"], n["func"]
        return (
            "LocalFunctionStat" if local else "FunctionStat",
            name["name"] if local else upstream(name),
            bool(func.get("self")),
            upstream_attributes(func),
            oracle_mark(func, upstream_func(func)),
        )
    if k == "AstStatTypeAlias":
        return (
            "TypeAliasStat",
            n["name"],
            n["exported"],
            tuple(
                tuple(ast_type(t) for t in n[key])
                for key in ("generics", "genericPacks")
            ),
            ast_type(n["value"]),
        )
    if k in {"AstStatBreak", "AstStatContinue"}:
        return (k.removeprefix("AstStat") + "Stat",)
    if k == "AstStatBlock":
        return upstream_block(n)
    raise ValueError(f"unexpected upstream node {k}")


def dump_batch(
    paths: list[Path],
    runtime: str,
    locations: bool = False,
    dialect: str | None = None,
    evidence: bool = False,
    resolve: bool = False,
) -> list[Ast]:
    lines = [
        "local dump",
        'if _VERSION == "Luau" then',
        '    dump = require("../../front/dump")',
        "else",
        '    dump = dofile("front/dump.luau")',
        "end",
    ]
    flag = "true" if locations else "false"
    mode = json.dumps(dialect) if dialect else "nil"
    detail = "true" if evidence else "false"
    resolution = "true" if resolve else "false"
    lines.extend(
        f"print(dump({literal(p.read_bytes())}, {flag}, {mode}, nil, {detail}, {resolution}))"
        for p in paths
    )
    with NamedTemporaryFile(
        dir=Path(__file__).parent, suffix=".luau", prefix=".compare-", mode="w"
    ) as runner:
        runner.write("\n".join(lines))
        runner.flush()
        run = subprocess.run(
            [runtime, runner.name],
            cwd=ROOT,
            capture_output=True,
            check=True,
            text=True,
            timeout=60,
        )
    result = run.stdout.splitlines()
    if len(result) != len(paths):
        raise ValueError("the dump runner did not report one tree per input")
    return [cast(Ast, json.loads(line)) for line in result]


def nodes_in(value: object) -> list[Ast]:
    found = []
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            found.append(item)
            if item.get("type") != "AstExprLocal":
                pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return found


Binding = tuple[str, str | None]


def checked_lexical_references(dump: Ast) -> dict[str, Binding]:
    refs: dict[tuple[str, str], Binding] = {}
    for name, namespace, kind, point, declaration, forbidden in dump["references"]:
        key = (namespace, point)
        if (
            kind not in {"global", "local", "upvalue"}
            or (declaration is None) != (kind == "global")
            or (namespace != "value" and kind == "upvalue")
            or key in refs
            or forbidden
        ):
            raise ValueError(f"invalid lexical receipt for {name!r} at {point}")
        refs[key] = (name, declaration)

    names: dict[tuple[str, str], str] = {}
    for node in nodes_in(dump["tree"]):
        kind = node.get("kind")
        if kind == "NameExpr":
            names_used = [("value", field(node, "token"))]
        elif kind == "TypeReference":
            names_used = [("type", field(node, "name"))]
            if "prefix" in node["fields"]:
                names_used.append(("type_module", field(node, "prefix")))
        elif kind == "GenericTypePack":
            names_used = [("pack", field(node, "name"))]
        else:
            continue
        for namespace, token in names_used:
            if token["kind"] == "identifier" and token["text"]:
                names[namespace, token["first"]] = token["text"]

    if names != {key: name for key, (name, _) in refs.items()}:
        difference = names.keys() ^ refs.keys()
        raise ValueError(f"lexical name coverage differs: {sorted(difference)[:8]}")
    return {point: binding for (ns, point), binding in refs.items() if ns == "value"}


def compare_lexical_references(dump: Ast, oracle: Ast, source: bytes) -> int:
    actual = checked_lexical_references(dump)
    convert = upstream_position_converter(source)
    expected: dict[str, Binding] = {}
    for node in nodes_in(oracle):
        kind = node.get("type")
        if kind != "AstExprLocal" and kind != "AstExprGlobal":
            continue
        at = convert(node["location"].split(" - ")[0])
        if kind == "AstExprLocal":
            binding = node["local"]
            expected[at] = (
                binding["name"],
                convert(binding["location"].split(" - ")[0]),
            )
        else:
            expected[at] = (node["global"], None)
    if actual != expected:
        at = min(
            key
            for key in actual.keys() | expected.keys()
            if actual.get(key) != expected.get(key)
        )
        raise ValueError(
            f"name {at}: resolver {actual.get(at)!r}, oracle {expected.get(at)!r}"
        )
    return len(actual)


def reference(path: Path, binary: Path) -> Ast:
    if not luau_valid(path, binary):
        raise ValueError(f"{path}: pinned parser rejected input")
    return cast(Ast, luau_tree(path, binary)["root"])


def uses_luau_types(value: object) -> bool:
    if isinstance(value, dict):
        kind = value.get("type")
        return (
            isinstance(kind, str)
            and (
                kind.startswith(("AstType", "AstStatDeclare"))
                or kind in {"AstStatTypeAlias", "AstExprTypeAssertion"}
                or (
                    kind == "AstStatBlock"
                    and any(item["type"] == "AstExprFunction" for item in value["body"])
                )
            )
        ) or any(uses_luau_types(item) for item in value.values())
    if isinstance(value, list):
        return any(uses_luau_types(item) for item in value)
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--untyped-corpus", action="store_true")
    group.add_argument("--pinned-corpus", action="store_true")
    parser.add_argument("--luau-source", type=Path, default=LUAU_SOURCE)
    parser.add_argument("--locations", action="store_true")
    parser.add_argument("--resolve", action="store_true")
    parser.add_argument("--interpreter", default=str(ROOT / ".seed/build/luau"))
    parser.add_argument("--luau-ast", type=Path, default=LUAU_AST)
    args = parser.parse_args()
    paths = sorted(
        {
            p.resolve()
            for q in args.files
            for p in (reference_files(q) if q.is_dir() else [q])
        }
    )
    corpus = (
        {p.resolve() for p in verified_reference_paths(args.luau_source)}
        if args.untyped_corpus or args.pinned_corpus
        else set()
    )
    paths = sorted(set(paths) | corpus)
    if not paths:
        parser.error("no source files")
    runtime = (
        str(Path(args.interpreter).resolve())
        if "/" in args.interpreter
        else args.interpreter
    )
    if args.resolve and not args.locations:
        parser.error("--resolve requires --locations")
    LOCATIONS.set(args.locations)
    failures = 0
    nodes = 0
    references = 0
    compared = 0
    skipped = 0
    deep = 0
    invalid_deep = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i in range(0, len(paths), 48):
            batch = paths[i : i + 48]
            eligible = []
            for path, ours in zip(
                batch,
                dump_batch(batch, runtime, args.locations, resolve=args.resolve),
                strict=True,
            ):
                if ours["nesting"] > LUAU_ORACLE_NESTING_LIMIT:
                    deep += 1
                    if ours["violations"] or not ours["lossless"]:
                        invalid_deep += 1
                        print(f"{path}: deep input failed local round-trip/invariants")
                    continue
                eligible.append((path, ours))
            oracle_rows = pool.map(
                lambda path: reference(path, args.luau_ast), (p for p, _ in eligible)
            )
            for (p, ours), theirs in zip(eligible, oracle_rows, strict=True):
                if args.untyped_corpus and p in corpus and uses_luau_types(theirs):
                    print(
                        f"typed (Step 5): {p.relative_to(args.luau_source.resolve())}"
                    )
                    skipped += 1
                    continue
                compared += 1
                try:
                    if (
                        ours["diagnostics"]
                        or ours["violations"]
                        or not ours["lossless"]
                    ):
                        raise ValueError(
                            f"diagnostics={ours['diagnostics']}, violations={ours['violations']}, lossless={ours['lossless']}"
                        )
                    if args.resolve:
                        references += compare_lexical_references(
                            ours, theirs, p.read_bytes()
                        )
                    actual = lub(ours["tree"])
                    expected = upstream(theirs)
                    if args.locations:
                        comparison = LocationComparison(p.read_bytes())
                        comparison.compare(actual, expected)
                        expected_count = upstream_location_count(theirs)
                        if comparison.nodes != expected_count:
                            raise ValueError(
                                f"checked {comparison.nodes} locations; oracle has {expected_count}"
                            )
                        nodes += comparison.nodes
                    elif actual != expected:
                        raise ValueError(f"actual={actual}\nexpected={expected}")
                except (KeyError, ValueError, IndexError) as error:
                    failures += 1
                    if failures <= 8:
                        print(f"{p}: {error}")
    check = "structurally and by location" if args.locations else "structurally"
    print(f"{compared - failures}/{compared} files agree {check} with pinned luau-ast")
    if args.locations:
        print(f"{nodes} expression, statement and attribute locations compared")
    if args.resolve:
        print(f"{references} value names compared against pinned lexical bindings")
    if args.untyped_corpus:
        print(f"{skipped} of 180 corpus files use syntax deferred to Step 5")
    print(
        f"Excluded {deep} input(s) from Luau oracle comparison (nesting above {LUAU_ORACLE_NESTING_LIMIT})"
    )
    if failures or invalid_deep or not compared:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

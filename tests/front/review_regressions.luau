-- Regression tests for review findings.
local Source, parse, syntax
if _VERSION == "Luau" then
    Source = require("../../front/source")
    parse = require("../../front/parser")
    syntax = require("../../front/syntax")
else
    Source = dofile("front/source.luau")
    parse = dofile("front/parser.luau")
    syntax = dofile("front/syntax.luau")
end

local function roundtrip(bytes)
    local source = Source.new(bytes)
    local tree = parse(source, {})
    local printed = syntax.print(tree, source)
    assert(printed == bytes, "round-trip failed for [" .. bytes .. "] got [" .. printed .. "]")
end

-- Missing closers must not duplicate the opener
roundtrip("(")
roundtrip("x[")
roundtrip("a:")

-- Unary vs power
local function kind(node) return node.kind end
local source = Source.new("-x^2")
local tree = parse(source, {})
-- The expression should be UnaryExpr whose operand is BinaryExpr of ^
local expr = tree.children[1]
assert(kind(expr) == "UnaryExpr", "expected UnaryExpr for -x^2")
print("review regression tests passed")

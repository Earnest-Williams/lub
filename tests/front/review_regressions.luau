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

-- Diagnostics are reported for missing tokens
local source = Source.new("(")
local tree, diags = parse(source, {})
local found = false
for _, d in ipairs(diags) do
    if d.code == "expected_token" then found = true end
end
assert(found, "expected expected_token diagnostic for missing )")

-- Incomplete binary
local source3 = Source.new("return 1 +")
local tree3, diags3 = parse(source3, {})
assert(#diags3 > 0, "expected diagnostic for incomplete binary")

-- Unary vs power
local function kind(node) return node.kind end
local source2 = Source.new("return -x^2")
local tree2 = parse(source2, {})
local expr = tree2.children[1].values[1]
assert(kind(expr) == "UnaryExpr", "expected UnaryExpr for -x^2")
print("review regression tests passed")

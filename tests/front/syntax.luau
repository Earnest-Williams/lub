-- Unit tests for syntax constructors, printer and checker.
local syntax, Source, parse
if _VERSION == "Luau" then
    syntax = require("../../front/syntax")
    Source = require("../../front/source")
    parse = require("../../front/parser")
else
    syntax = dofile("front/syntax.luau")
    Source = dofile("front/source.luau")
    parse = dofile("front/parser.luau")
end

local function assertEqual(a, b, msg)
    assert(a == b, (msg or "") .. " expected " .. tostring(b) .. " got " .. tostring(a))
end

-- Constructors
local t = syntax.token("identifier", 0, 1, {}, nil)
assertEqual(t.tag, "token")
assertEqual(t.kind, "identifier")

local m = syntax.missing("end", 5)
assertEqual(m.missing, true)
assertEqual(m.first, 5)
assertEqual(m.limit, 5)

local n = syntax.node("Chunk", {t, m})
assertEqual(n.kind, "Chunk")
assertEqual(#n.children, 2)

-- Printer (needs a Source)
local source = Source.new("x")
local printed = syntax.print(n, source)
assertEqual(printed, "x")  -- missing token prints nothing

-- Checker: good tree
local eof = syntax.token("eof", 1, 1, {}, nil)
local good = syntax.node("Chunk", {t, eof})
local viol = syntax.check(good, source)
assertEqual(#viol, 0, "good tree should have no violations")

-- Checker: missing eof
local bad1 = syntax.node("Chunk", {t})
local viol1 = syntax.check(bad1, source)
assert(#viol1 > 0, "missing eof should be reported")

-- Checker: duplicate token
local bad2 = syntax.node("Chunk", {t, t, eof})
local viol2 = syntax.check(bad2, source)
assert(#viol2 > 0, "duplicate token should be reported")

print("syntax unit tests passed")

local words = Source.new("a  b -- tail")
local function fixture()
    local a = syntax.token("identifier", 0, 1)
    local blank = {kind = "whitespace", first = 1, limit = 3}
    local b = syntax.token("identifier", 3, 4, {blank})
    local tail = syntax.token("eof", 12, 12, {
        {kind = "whitespace", first = 4, limit = 5},
        {kind = "line_comment", first = 5, limit = 12},
    })
    return syntax.node("Chunk", {a,b,tail}), a, b, tail
end

local function reject(edit, why)
    local root, a, b, tail = fixture()
    edit(root, a, b, tail)
    assert(#syntax.check(root, words) > 0, why)
end

local sample, a, b, tail = fixture()
sample.name = a
sample.names = {a,b}
assertEqual(#syntax.check(sample, words), 0)
assertEqual(syntax.print(sample, words), words.bytes)
reject(function(root, _, b, tail) root.children = {b,tail} end, "omitted token")
reject(function(root, a, b, tail) root.children = {b,a,tail} end, "reordered tokens")
reject(function(root, a, b, tail) root.children = {a,b,syntax.node("Block",{tail})} end, "nested eof")
reject(function(_, _, b) b.leading = {} end, "lost whitespace")
reject(function(_, _, _, tail) tail.leading[2] = tail.leading[1] end, "replaced trailing comment")
reject(function(_, a) a.diagnostic = "fake" end, "invented lexical diagnostic")
reject(function(root) root.named = syntax.missing("end", 12) end, "foreign named field")
reject(function(root, a) root.names = {a,syntax.missing("end", 12)} end, "foreign named list item")
reject(function(root, a, b, tail)
    local wrapper = syntax.node("Block",{a})
    root.children = {wrapper,b,tail}
    root.named = a
end, "named field points to grandchild")
reject(function(root) root.limit = 4 end, "wrong node span")
reject(function(root) root.children[2] = nil end, "sparse children")
reject(function(root) root.children[1] = root end, "cyclic node")
reject(function(root)
    local m = syntax.missing("end", 4)
    m.limit = 5
    table.insert(root.children, 3, m)
end, "nonzero-width missing token")
reject(function(root)
    local m = syntax.missing("end", 4)
    m.leading = {{kind = "whitespace", first = 4, limit = 5}}
    table.insert(root.children, 3, m)
end, "missing token with trivia")
reject(function(root) table.insert(root.children, 3, syntax.missing("end", 0)) end, "out-of-order insertion")

local missingOnly = syntax.node("ErrorExpr", {syntax.missing("x", 5), syntax.missing("y", 7)})
assertEqual(missingOnly.first, 5)
assertEqual(missingOnly.limit, 5)
local mixed = syntax.node("Block", {syntax.missing("x", 1), b, missingOnly})
assertEqual(mixed.first, 3)
assertEqual(mixed.limit, 4)
assertEqual(syntax.print(syntax.node("Chunk", {a,b,missingOnly,tail}), words), words.bytes)

print("15 invalid syntax trees rejected; ordered trivia, child fields, and spans verified")


local _, discovery = parse(Source.new("("))
assertEqual(#discovery, 3)
local discoveredFirst, discoveredSecond, discoveredThird = discovery[1], discovery[2], discovery[3]
assertEqual(discoveredFirst.first, 1)
assertEqual(discoveredSecond.first, 1)
assertEqual(discoveredThird.first, 0)
local ordered = syntax.sorted_diagnostics(discovery)
assert(ordered ~= discovery)
assertEqual(#ordered, #discovery)
assertEqual(ordered[1], discoveredThird)
assertEqual(ordered[2], discoveredFirst)
assertEqual(ordered[3], discoveredSecond)
assertEqual(discovery[1], discoveredFirst)
assertEqual(discovery[2], discoveredSecond)
assertEqual(discovery[3], discoveredThird)

local wide = {first = 1, limit = 3, code = "wide"}
local tieA = {first = 1, limit = 2, code = "tie_a"}
local tieB = {first = 1, limit = 2, code = "tie_b"}
local earlier = {first = 0, limit = 3, code = "earlier"}
local spans = {wide, tieA, earlier, tieB}
local ranked = syntax.sorted_diagnostics(spans)
assertEqual(#ranked, #spans)
assertEqual(ranked[1], earlier)
assertEqual(ranked[2], tieA)
assertEqual(ranked[3], tieB)
assertEqual(ranked[4], wide)
assertEqual(spans[1], wide)
assertEqual(spans[2], tieA)
assertEqual(spans[3], earlier)
assertEqual(spans[4], tieB)
local empty = {}
local sortedEmpty = syntax.sorted_diagnostics(empty)
assert(sortedEmpty ~= empty)
assertEqual(#sortedEmpty, 0)

print("diagnostic sorting preserves discovery order and record identity")

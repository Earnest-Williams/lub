-- Unit tests for syntax constructors, printer and checker.
local syntax, Source
if _VERSION == "Luau" then
    syntax = require("../../front/syntax")
    Source = require("../../front/source")
else
    syntax = dofile("front/syntax.luau")
    Source = dofile("front/source.luau")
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

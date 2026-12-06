-- Recovery diagnostics for incomplete blocks.
local Source, parse
if _VERSION == "Luau" then
    Source = require("../../front/source")
    parse = require("../../front/parser")
else
    Source = dofile("front/source.luau")
    parse = dofile("front/parser.luau")
end

local function hasExpectedEnd(diags)
    for _, d in ipairs(diags) do
        if d.code == "expected_token" and d.detail == "end" then return true end
    end
    return false
end

local _, diags1 = parse(Source.new("do"), {})
assert(hasExpectedEnd(diags1), "do without end should diagnose")

local _, diags2 = parse(Source.new("while true do"), {})
assert(hasExpectedEnd(diags2), "while without end should diagnose")

local _, diags3 = parse(Source.new("if true then"), {})
assert(hasExpectedEnd(diags3), "if without end should diagnose")

local _, diags4 = parse(Source.new("for i = 1, 10 do"), {})
assert(hasExpectedEnd(diags4), "for without end should diagnose")

local _, diags5 = parse(Source.new("function f()"), {})
assert(hasExpectedEnd(diags5), "function without end should diagnose")

local function hasExpectedUntil(diags)
    for _, d in ipairs(diags) do
        if d.code == "expected_token" and d.detail == "until" then return true end
    end
    return false
end
local _, diags6 = parse(Source.new("repeat"), {})
assert(hasExpectedUntil(diags6), "repeat without until should diagnose")

print("recovery diagnostics for incomplete blocks passed")

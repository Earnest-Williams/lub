-- Robustness tests: hostile inputs must not crash and must round-trip.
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

local function check(bytes, label)
    local source = Source.new(bytes)
    local tree, diags = parse(source, {})
    local printed = syntax.print(tree, source)
    assert(printed == bytes, "round-trip failed for " .. label)
    -- Must not have crashed; diagnostics are allowed
    print(label .. " ok (diags=" .. #diags .. ")")
end

-- Nested parentheses (under the limit)
check(string.rep("(", 50) .. string.rep(")", 50), "nested parens 50")

-- Nested do blocks (under the limit)
check(string.rep("do ", 20) .. string.rep("end ", 20), "nested do 20")

-- File of only 0xFF bytes
check(string.rep(string.char(255), 100), "0xFF bytes")

-- Unclosed long string
check("[[unclosed", "unclosed long string")

-- Number with many underscores
check("1" .. string.rep("_", 100) .. "0", "number with underscores")

-- Random-ish byte string
local random = ""
for i = 1, 200 do
    random = random .. string.char(math.random(0, 255))
end
check(random, "random bytes")

print("robustness tests passed")

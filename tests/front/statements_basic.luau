-- Basic statement structure tests.
local Source, parse
if _VERSION == "Luau" then
    Source = require("../../front/source")
    parse = require("../../front/parser")
else
    Source = dofile("front/source.luau")
    parse = dofile("front/parser.luau")
end

local function check(bytes, expectedKind)
    local source = Source.new(bytes)
    local tree = parse(source, {})
    local stmt = tree.children[1]
    assert(stmt and stmt.kind == expectedKind, "expected " .. expectedKind .. " for " .. bytes)
end

check("return 1", "ReturnStat")
check("break", "BreakStat")
check("do end", "DoStat")
print("basic statement tests passed")

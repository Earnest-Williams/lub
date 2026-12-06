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
check("while true do end", "WhileStat")
check("if true then end", "IfStat")
check("for i = 1, 10 do end", "NumericForStat")
check("repeat until true", "RepeatStat")
check("function f() end", "FunctionStat")
check("a = 1", "AssignStat")
check("print(1)", "CallStat")
print("basic statement tests passed")

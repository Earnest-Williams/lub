-- Statement structure tests.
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

local function firstStmt(bytes)
    local source = Source.new(bytes)
    local tree = parse(source, {})
    return tree.children[1]
end

local function check(bytes, expectedKind)
    local stmt = firstStmt(bytes)
    assert(stmt and stmt.kind == expectedKind, "for [" .. bytes .. "] expected " .. expectedKind .. " got " .. (stmt and stmt.kind or "nil"))
end

-- Core statements
check("return 1", "ReturnStat")
check("break", "BreakStat")
check("continue", "ContinueStat")
check("do end", "DoStat")
check("while true do end", "WhileStat")
check("if true then end", "IfStat")
check("for i = 1, 10 do end", "NumericForStat")
check("function f() end", "FunctionStat")
check("repeat until true", "RepeatStat")
check("local x = 1", "LocalStat")
check("a = 1", "AssignStat")
check("print(1)", "CallStat")
check(";", "EmptyStat")

-- Nested
check("do return 1 end", "DoStat")
check("if true then local x = 1 end", "IfStat")

print("statement structure tests passed")

-- Basic type assertion and type-related structure tests.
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

local function exprOf(bytes)
    local source = Source.new("return " .. bytes)
    local tree = parse(source, {})
    local ret = tree.children[1]
    if ret and ret.kind == "ReturnStat" and ret.children and ret.children[2] then
        return ret.children[2]
    end
    for _, child in ipairs(tree.children) do
        if child.tag == "node" then return child end
    end
    return nil
end

local function check(bytes, expectedKind)
    local expr = exprOf(bytes)
    assert(expr and expr.kind == expectedKind, "for [" .. bytes .. "] expected " .. expectedKind .. " got " .. (expr and expr.kind or "nil"))
end

check("x :: number", "TypeAssertionExpr")
check("a :: string", "TypeAssertionExpr")
check("(1) :: boolean", "TypeAssertionExpr")

-- Type alias statements
local function stmtOf(bytes)
    local source = Source.new(bytes)
    local tree = parse(source, {})
    return tree.children[1]
end

local function checkStmt(bytes, expectedKind)
    local stmt = stmtOf(bytes)
    assert(stmt and stmt.kind == expectedKind, "for [" .. bytes .. "] expected " .. expectedKind .. " got " .. (stmt and stmt.kind or "nil"))
end

checkStmt("type Foo = number", "TypeAliasStat")
checkStmt("export type Bar = string", "ExportTypeStat")

print("basic type assertion tests passed")

-- Basic expression structure tests.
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

local function kindOf(node)
    return node.kind or "?"
end

local function check(bytes, expectedKind)
    local source = Source.new("return " .. bytes)
    local tree = parse(source, {})
    -- return <expr> so the expression is the child of ReturnStat
    local ret = tree.children[1]
    local expr = ret and ret.children and ret.children[2] or tree.children[1]
    assert(kindOf(expr) == expectedKind, "expected " .. expectedKind .. " got " .. kindOf(expr) .. " for " .. bytes)
end

check("1 + 2", "BinaryExpr")
check("not true", "UnaryExpr")
check("(1)", "ParenExpr")
check("a", "NameExpr")
check("nil", "NilExpr")
check("a.b", "FieldExpr")
check("a[1]", "IndexExpr")
check("f()", "CallExpr")
check("{1, 2}", "TableExpr")
check("function() end", "FunctionExpr")
print("basic expression structure tests passed")

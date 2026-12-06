-- Expression structure tests using compact form.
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
    -- Fallback: first node child
    for _, child in ipairs(tree.children) do
        if child.tag == "node" then return child end
    end
    return nil
end

local function check(bytes, expected)
    local expr = exprOf(bytes)
    local got = syntax.compact(expr)
    assert(got == expected, "for [" .. bytes .. "] expected " .. expected .. " got " .. got)
end

-- Binary and associativity
check("1 + 2 + 3", "(BinaryExpr (BinaryExpr (NumberExpr) (NumberExpr)) (NumberExpr))")
check("1 .. 2 .. 3", "(BinaryExpr (NumberExpr) (BinaryExpr (NumberExpr) (NumberExpr)))")
check("1 * 2 + 3", "(BinaryExpr (BinaryExpr (NumberExpr) (NumberExpr)) (NumberExpr))")
check("1 + 2 * 3", "(BinaryExpr (NumberExpr) (BinaryExpr (NumberExpr) (NumberExpr)))")

-- Unary vs power
check("-x^2", "(UnaryExpr (BinaryExpr (NameExpr) (NumberExpr)))")
check("2^-3", "(BinaryExpr (NumberExpr) (UnaryExpr (NumberExpr)))")

-- Suffixes
check("a.b", "(FieldExpr (NameExpr))")
check("a[1]", "(IndexExpr (NameExpr) (NumberExpr))")
check("f()", "(CallExpr (NameExpr))")
check("a:b()", "(MethodCallExpr (NameExpr))")

-- Tables and functions
check("{1, 2}", "(TableExpr)")
check("function() end", "(FunctionExpr)")

-- Parentheses
check("(1 + 2)", "(ParenExpr (BinaryExpr (NumberExpr) (NumberExpr)))")

print("expression compact-form tests passed")

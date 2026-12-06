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

local count = 0

local function exprOf(bytes)
    local source = Source.new("return " .. bytes)
    local tree, diags = parse(source, {})
    assert(#diags == 0 and #syntax.check(tree, source) == 0, bytes)
    assert(syntax.print(tree, source) == source.bytes, bytes)
    local ret = tree.children[1]
    assert(ret.kind == "ReturnStat" and #ret.values == 1, bytes)
    return ret.values[1], source
end

local function check(bytes, expected)
    local expr = exprOf(bytes)
    local got = syntax.compact(expr)
    assert(got == expected, "for [" .. bytes .. "] expected " .. expected .. " got " .. got)
    count = count + 1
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
check("{1, 2}", "(TableExpr (ListField (NumberExpr)) (ListField (NumberExpr)))")
check("function() end", "(FunctionExpr (FunctionBody (Block)))")

-- Parentheses
check("(1 + 2)", "(ParenExpr (BinaryExpr (NumberExpr) (NumberExpr)))")

for _, op in ipairs({"or","and","<",">","<=",">=","~=","==","..","+","-","*","/","//","%","^"}) do
    local tree, source = exprOf("a " .. op .. " b")
    assert(source:slice(tree.op.first, tree.op.limit) == op and tree.left.kind == "NameExpr")
    count = count + 1
    local shape = "(BinaryExpr (BinaryExpr (NameExpr) (NameExpr)) (NameExpr))"
    if op == "^" or op == ".." then
        shape = "(BinaryExpr (NameExpr) (BinaryExpr (NameExpr) (NameExpr)))"
    end
    check("a " .. op .. " b " .. op .. " c", shape)
    check("(a " .. op .. " b)", "(ParenExpr (BinaryExpr (NameExpr) (NameExpr)))")
end

for _, item in ipairs({
    {"nil", "NilExpr"}, {"true", "TrueExpr"}, {"false", "FalseExpr"},
    {"'a'", "StringExpr"}, {"[[a]]", "StringExpr"}, {"`hi`", "StringExpr"},
    {"0x1a", "NumberExpr"}, {"0b100", "NumberExpr"}, {"1_025", "NumberExpr"},
    {"a:b(1,2)", "MethodCallExpr"}, {"f'hi'", "CallExpr"}, {"a:b'hi'", "MethodCallExpr"},
    {"f{1}", "CallExpr"}, {"a:b{1}", "MethodCallExpr"}, {"(f)(1).x[2]", "IndexExpr"},
    {"`a{1}b`", "InterpStringExpr"}, {"`a{`b{1}`}`", "InterpStringExpr"},
    {"if a then b elseif c then d else e", "IfExpr"},
    {"x :: T", "TypeAssertionExpr"}, {"x :: M.T", "TypeAssertionExpr"},
    {"not x", "UnaryExpr"}, {"#t", "UnaryExpr"}, {"-x", "UnaryExpr"},
    {"{a = 1; [2] = 3, 4,}", "TableExpr"},
    {"function<T, U...>(a: T, ...: U...): U... return ... end", "FunctionExpr"},
}) do
    local tree = exprOf(item[1])
    assert(tree.kind == item[2], item[1])
    count = count + 1
end
assert(count >= 80)
print(count .. " expression structure cases passed")

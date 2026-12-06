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

local verified = 0

local function valid(bytes, kinds, verify)
    local source = Source.new(bytes)
    local tree, diags = parse(source)
    assert(#diags == 0, bytes .. ": " .. (diags[1] and diags[1].code or ""))
    assert(#syntax.check(tree, source) == 0 and syntax.print(tree, source) == bytes, bytes)
    for i, kind in ipairs(kinds) do assert(tree.children[i].kind == kind, bytes) end
    assert(#tree.children == #kinds + 1 and tree.children[#tree.children].kind == "eof", bytes)
    if verify then verify(tree.children[1], source) end
    verified = verified + 1
end

for i = 1, 8 do
    local name = "x" .. i
    valid("local " .. name .. ", y = 1, 2", {"LocalStat"}, function(n)
        assert(#n.names == 2 and #n.values == 2 and n.values[2].kind == "NumberExpr")
    end)
    valid("local " .. name .. ": number", {"LocalStat"}, function(n)
        assert(n.names[1].annotation.kind == "TypeReference" and #n.values == 0)
    end)
    valid(name .. ", t.foo, t[2] = 3, 4, 5", {"AssignStat"}, function(n)
        assert(#n.targets == 3 and n.targets[2].kind == "FieldExpr" and n.targets[3].kind == "IndexExpr")
    end)
    valid(name .. " += " .. i, {"CompoundAssignStat"}, function(n, source)
        assert(source:slice(n.op.first, n.op.limit) == "+=" and n.target.kind == "NameExpr")
    end)
    valid("f:" .. name .. "(1)", {"CallStat"}, function(n)
        assert(n.call.kind == "MethodCallExpr" and #n.call.args == 1)
    end)
    valid("for " .. name .. " = 1, 5, 2 do continue end", {"NumericForStat"}, function(n)
        assert(n.step.kind == "NumberExpr" and n.body.children[1].kind == "ContinueStat")
    end)
    valid("for " .. name .. ", v in next, t do break end", {"GenericForStat"}, function(n)
        assert(#n.names == 2 and #n.values == 2 and n.body.children[1].kind == "BreakStat")
    end)
    valid("while " .. name .. " do repeat f() until done end", {"WhileStat"}, function(n)
        assert(n.body.children[1].kind == "RepeatStat")
    end)
    valid("if " .. name .. " then f() elseif b then g() else h() end", {"IfStat"}, function(n)
        assert(#n.clauses == 1 and n.clauses[1].body.children[1].kind == "CallStat")
        assert(n.otherwise.kind == "ElseClause")
    end)
    valid("function t.a:" .. name .. "(a, ...) return a, ... end", {"FunctionStat"}, function(n)
        assert(n.method == n.name and n.body.vararg.kind == "Param")
        assert(#n.body.body.children[1].values == 2)
    end)
    valid("@native local function " .. name .. "(v) return v end", {"LocalFunctionStat"}, function(n)
        assert(#n.attributes == 1 and n.attributes[1].kind == "Attribute")
    end)
    valid("local function " .. name .. "<T, U...>(a: T, ...: U...): U... return ... end",
        {"LocalFunctionStat"}, function(n)
            assert(n.body.generics.kind == "GenericList" and n.body.vararg.annotation.kind == "GenericTypePack")
        end)
    valid("do do do do do f(" .. i .. ") end end end end end", {"DoStat"}, function(n)
        for _ = 1, 5 do n = n.body.children[1] end
        assert(n.kind == "CallStat")
    end)
end

valid("local x = 1\nlocal y = 2\nreturn x, y", {"LocalStat", "LocalStat", "ReturnStat"})
valid("continue=1; continue(x)", {"AssignStat", "EmptyStat", "CallStat"})
valid("type(x); export(x)", {"CallStat", "EmptyStat", "CallStat"})
valid("loop();", {"CallStat", "EmptyStat"})
valid("return", {"ReturnStat"}, function(n) assert(#n.values == 0) end)
valid("f(); (g)()", {"CallStat", "EmptyStat", "CallStat"})
valid("if true then return 1 else return 2 end", {"IfStat"})

local function invalid(bytes, code)
    local source = Source.new(bytes)
    local tree, diags = parse(source)
    assert(#syntax.check(tree, source) == 0 and syntax.print(tree, source) == bytes, bytes)
    for _, diag in ipairs(diags) do if diag.code == code then return end end
    error(bytes .. ": expected diagnostic " .. code)
end
invalid("while true do break f() end", "break_not_last")
invalid("while true do continue f() end", "unexpected_token")
invalid("do return 1; f() end", "return_not_last")
invalid("local x=f\n(g)()", "ambiguous_call")
invalid("f\n(g)()", "ambiguous_call")
invalid("f:m\n(x)", "ambiguous_call")
invalid("f();;", "unexpected_token")
invalid("local @native function f() end", "expected_token")
invalid("f() = 1", "invalid_assignment_target")
invalid("(x) = 1", "invalid_assignment_target")
invalid("continue", "unexpected_token")
invalid("break", "unexpected_token")
assert(verified >= 100)
print(verified .. " exact statement cases and 12 rejection cases passed")

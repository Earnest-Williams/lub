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
local cases = {
    {"do", "expected_token[end]@2:2", "(Chunk (DoStat (Block)))"},
    {"while true do", "expected_token[end]@13:13", "(Chunk (WhileStat (TrueExpr) (Block)))"},
    {"if true then", "expected_token[end]@12:12", "(Chunk (IfStat (TrueExpr) (Block)))"},
    {"for i = 1, 2 do", "expected_token[end]@15:15", "(Chunk (NumericForStat (Param) (NumberExpr) (NumberExpr) (Block)))"},
    {"for k in values do", "expected_token[end]@18:18", "(Chunk (GenericForStat (Param) (NameExpr) (Block)))"},
    {"local function f()", "expected_token[end]@18:18", "(Chunk (LocalFunctionStat (FunctionBody (Block))))"},
    {"function f(a)", "expected_token[end]@13:13", "(Chunk (FunctionStat (NameExpr) (FunctionBody (Param) (Block))))"},
    {"return function()", "expected_token[end]@17:17", "(Chunk (ReturnStat (FunctionExpr (FunctionBody (Block)))))"},
    {"if x local y=1 end", "expected_token[then]@5:5", "(Chunk (IfStat (NameExpr) (Block (LocalStat (Param) (NumberExpr)))))"},
    {"while x local y=1 end", "expected_token[do]@8:8", "(Chunk (WhileStat (NameExpr) (Block (LocalStat (Param) (NumberExpr)))))"},
    {"for i=1,2 local y=1 end", "expected_token[do]@10:10", "(Chunk (NumericForStat (Param) (NumberExpr) (NumberExpr) (Block (LocalStat (Param) (NumberExpr)))))"},
    {"for k in it return end", "expected_token[do]@12:12", "(Chunk (GenericForStat (Param) (NameExpr) (Block (ReturnStat))))"},
    {"repeat if x then until true", "expected_token[end]@17:17", "(Chunk (RepeatStat (Block (IfStat (NameExpr) (Block))) (TrueExpr)))"},
    {"do while x do else local y=1", "expected_token[end]@14:14 expected_token[end]@14:14 unexpected_token@14:18", "(Chunk (DoStat (Block (WhileStat (NameExpr) (Block)))) (ErrorStat) (LocalStat (Param) (NumberExpr)))"},
    {"if x then while y do elseif z then return end", "expected_token[end]@21:21", "(Chunk (IfStat (NameExpr) (Block (WhileStat (NameExpr) (Block))) (ElseIfClause (NameExpr) (Block (ReturnStat)))))"},
    {"local function f() else return", "expected_token[end]@19:19 unexpected_token@19:23", "(Chunk (LocalFunctionStat (FunctionBody (Block))) (ErrorStat) (ReturnStat))"},
    {"for i = 1 2 do end", "expected_token[,]@10:10", "(Chunk (NumericForStat (Param) (NumberExpr) (NumberExpr) (Block)))"},
    {"for i, j iter() do end", "expected_token[in]@9:9", "(Chunk (GenericForStat (Param) (Param) (CallExpr (NameExpr)) (Block)))"},
    {"for i, j 1 do end", "expected_token[in]@9:9", "(Chunk (GenericForStat (Param) (Param) (NumberExpr) (Block)))"},
    {"a,b 1,2", "expected_token[=]@4:4", "(Chunk (AssignStat (NameExpr) (NameExpr) (NumberExpr) (NumberExpr)))"},
    {"type T number", "expected_token[=]@7:7", "(Chunk (TypeAliasStat (TypeReference)))"},
    {"type T = Box<A", "expected_token[>]@14:14", "(Chunk (TypeAliasStat (TypeReference (TypeReference))))"},
    {"type T = {a: A", "expected_token[}]@14:14", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)))))"},
    {"type T = (A", "expected_token[)]@11:11", "(Chunk (TypeAliasStat (GroupedType (TypeReference))))"},
    {"type T = (A) ->", "expected_type@15:15", "(Chunk (TypeAliasStat (FunctionType (TypeReference) (ReturnTypeList (ErrorType)))))"},
    {"type T =", "expected_type@8:8", "(Chunk (TypeAliasStat (ErrorType)))"},
    {"type T = A |", "expected_type@12:12", "(Chunk (TypeAliasStat (UnionType (TypeReference) (ErrorType))))"},
    {"type T = {a: }", "expected_type@13:13", "(Chunk (TypeAliasStat (TableType (TypeProperty (ErrorType)))))"},
    {"local x:", "expected_type@8:8", "(Chunk (LocalStat (Param (ErrorType))))"},
    {"local x: =", "expected_type@9:9 expected_expression@10:10", "(Chunk (LocalStat (Param (ErrorType)) (ErrorExpr)))"},
    {"local = 1", "expected_token[name]@6:6", "(Chunk (LocalStat (Param) (NumberExpr)))"},
    {"local a, = 2", "expected_token[name]@9:9", "(Chunk (LocalStat (Param) (Param) (NumberExpr)))"},
    {"local a, ", "expected_token[name]@9:9", "(Chunk (LocalStat (Param) (Param)))"},
    {"local a = ,3", "expected_expression@10:10", "(Chunk (LocalStat (Param) (ErrorExpr) (NumberExpr)))"},
    {"local a =", "expected_expression@9:9", "(Chunk (LocalStat (Param) (ErrorExpr)))"},
    {"return (", "expected_expression@8:8 expected_token[)]@8:8", "(Chunk (ReturnStat (ParenExpr (ErrorExpr))))"},
    {"return (x", "expected_token[)]@9:9", "(Chunk (ReturnStat (ParenExpr (NameExpr))))"},
    {"return f(x", "expected_token[)]@10:10", "(Chunk (ReturnStat (CallExpr (NameExpr) (NameExpr))))"},
    {"return f(x, )", "expected_expression@12:12", "(Chunk (ReturnStat (CallExpr (NameExpr) (NameExpr) (ErrorExpr))))"},
    {"return a[b", "expected_token[]]@10:10", "(Chunk (ReturnStat (IndexExpr (NameExpr) (NameExpr))))"},
    {"return a[]", "expected_expression@9:9", "(Chunk (ReturnStat (IndexExpr (NameExpr) (ErrorExpr))))"},
    {"return {[x] 1}", "expected_token[=]@12:12", "(Chunk (ReturnStat (TableExpr (KeyedField (NameExpr) (NumberExpr)))))"},
    {"return {[x = 1}", "expected_token[]]@11:11", "(Chunk (ReturnStat (TableExpr (KeyedField (NameExpr) (NumberExpr)))))"},
    {"return {a = 1", "expected_token[}]@13:13", "(Chunk (ReturnStat (TableExpr (NamedField (NumberExpr)))))"},
    {"return {,}", "expected_expression@8:8", "(Chunk (ReturnStat (TableExpr (ListField (ErrorExpr)))))"},
    {"return if x then y", "expected_token[else]@18:18 expected_expression@18:18", "(Chunk (ReturnStat (IfExpr (NameExpr) (NameExpr) (ErrorExpr))))"},
    {"return if x y else z", "expected_token[then]@12:12", "(Chunk (ReturnStat (IfExpr (NameExpr) (NameExpr) (NameExpr))))"},
    {"return x ::", "expected_type@11:11", "(Chunk (ReturnStat (TypeAssertionExpr (NameExpr) (ErrorType))))"},
    {"return x + )", "expected_expression@11:11 unexpected_token@11:12", "(Chunk (ReturnStat (BinaryExpr (NameExpr) (ErrorExpr))) (ErrorStat))"},
    {"return #end", "expected_expression@8:8 unexpected_token@8:11", "(Chunk (ReturnStat (UnaryExpr (ErrorExpr))) (ErrorStat))"},
    {"return x ^ ", "expected_expression@11:11", "(Chunk (ReturnStat (BinaryExpr (NameExpr) (ErrorExpr))))"},
    {"a + b", "unexpected_token@0:5", "(Chunk (ErrorStat (BinaryExpr (NameExpr) (NameExpr))))"},
    {"f() = 1", "invalid_assignment_target@0:3", "(Chunk (AssignStat (CallExpr (NameExpr)) (NumberExpr)))"},
    {"f()\n= x()", "invalid_assignment_target@4:5", "(Chunk (AssignStat (CallExpr (NameExpr)) (CallExpr (NameExpr))))"},
    {"f()\n, g = 1, 2", "invalid_assignment_target@4:5", "(Chunk (AssignStat (CallExpr (NameExpr)) (NameExpr) (NumberExpr) (NumberExpr)))"},
    {"f()\n:: T", "unexpected_token@4:6", "(Chunk (ErrorStat (TypeAssertionExpr (CallExpr (NameExpr)) (TypeReference))))"},
    {"f()\n . field g()", "unexpected_token@5:6", "(Chunk (ErrorStat (FieldExpr (CallExpr (NameExpr)))) (CallStat (CallExpr (NameExpr))))"},
    {"(a) = 1", "invalid_assignment_target@0:3", "(Chunk (AssignStat (ParenExpr (NameExpr)) (NumberExpr)))"},
    {"a,b = ", "expected_expression@6:6", "(Chunk (AssignStat (NameExpr) (NameExpr) (ErrorExpr)))"},
    {"end", "unexpected_token@0:3", "(Chunk (ErrorStat))"},
    {")", "unexpected_token@0:1", "(Chunk (ErrorStat))"},
    {") ] } local x=1", "unexpected_token@0:5", "(Chunk (ErrorStat) (LocalStat (Param) (NumberExpr)))"},
    {"end local ok=1", "unexpected_token@0:3", "(Chunk (ErrorStat) (LocalStat (Param) (NumberExpr)))"},
    {"local x=1; ; local y=2", "unexpected_token@11:12", "(Chunk (LocalStat (Param) (NumberExpr)) (EmptyStat) (EmptyStat) (LocalStat (Param) (NumberExpr)))"},
    {"do ; end", "unexpected_token@3:4", "(Chunk (DoStat (Block (EmptyStat))))"},
    {"if true then end end", "unexpected_token@17:20", "(Chunk (IfStat (TrueExpr) (Block)) (ErrorStat))"},
    {"function f() local bad = 'abc", "unterminated_string@25:29 expected_token[end]@29:29", "(Chunk (FunctionStat (NameExpr) (FunctionBody (Block (LocalStat (Param) (StringExpr))))))"},
    {"repeat until", "expected_expression@12:12", "(Chunk (RepeatStat (Block) (ErrorExpr)))"},
    {"f(1,2]", "expected_token[)]@5:5 unexpected_token@5:6", "(Chunk (CallStat (CallExpr (NameExpr) (NumberExpr) (NumberExpr))) (ErrorStat))"},
    {"local x = (1 @native function f() end", "expected_token[)]@13:13", "(Chunk (LocalStat (Param) (ParenExpr (NumberExpr))) (FunctionStat (Attribute) (NameExpr) (FunctionBody (Block))))"},
    {"return x[ a , b]", "expected_token[]]@12:12 unexpected_token@15:16", "(Chunk (ReturnStat (IndexExpr (NameExpr) (NameExpr)) (NameExpr)) (ErrorStat))"},
    {"return f(1 => )", "expected_token[)]@11:11 unexpected_token@11:15", "(Chunk (ReturnStat (CallExpr (NameExpr) (NumberExpr))) (ErrorStat))"},
    {"a % ? 4", "expected_expression@4:4 unexpected_token@0:3 unexpected_token@4:7", "(Chunk (ErrorStat (BinaryExpr (NameExpr) (ErrorExpr))) (ErrorStat))"},
    {"type T = A | & B", "expected_type@13:13 expected_type@13:14", "(Chunk (TypeAliasStat (UnionType (TypeReference) (ErrorType) (TypeReference))))"},
    {"return thing(1, ? 2)", "expected_expression@16:16 unexpected_token@16:19", "(Chunk (ReturnStat (CallExpr (NameExpr) (NumberExpr) (ErrorExpr) (ErrorExpr))))"},
    {"local function { f() end", "unexpected_token@15:16", "(Chunk (LocalFunctionStat (ErrorExpr) (FunctionBody (Block))))"},
    {"return f(1 ? #)", "unexpected_token@11:14", "(Chunk (ReturnStat (CallExpr (NameExpr) (NumberExpr) (ErrorExpr))))"},
    {"local x = 1e", "malformed_number@10:12", "(Chunk (LocalStat (Param) (NumberExpr)))"},
    {"do local x = end", "expected_expression@13:13", "(Chunk (DoStat (Block (LocalStat (Param) (ErrorExpr)))))"},
    {"local x = \"lost", "unterminated_string@10:15", "(Chunk (LocalStat (Param) (StringExpr)))"},
    {"--[=[unclosed", "unterminated_long_comment@0:13", "(Chunk)"},
    {"type X = Box<?>", "expected_type@13:13", "(Chunk (TypeAliasStat (TypeReference (UnionType (ErrorType)))))"},
    {"function f() local bad = 'abc\nlocal ok = 1\nend; return 2",
        "unterminated_string@25:29",
        "(Chunk (FunctionStat (NameExpr) (FunctionBody (Block (LocalStat (Param) (StringExpr)) (LocalStat (Param) (NumberExpr))))) (EmptyStat) (ReturnStat (NumberExpr)))"},
    {"type T = {a: number, read", "unexpected_token@21:25 expected_token[}]@25:25", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))))"},
    {"type T = {a: number, write write [string]: number}", "unexpected_token@21:26 expected_token[}]@27:27 expected_token[arguments]@49:49 unexpected_token@49:50", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))) (CallStat (MethodCallExpr (IndexExpr (NameExpr) (NameExpr)))) (ErrorStat))"},
    {"type T = {a: number, write ]", "unexpected_token@21:26 expected_token[}]@27:27 unexpected_token@27:28", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))) (ErrorStat))"},
    {"type T={x:T,read}", "unexpected_token@12:16", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))))"},
    {"type T={x:T;write}", "unexpected_token@12:17", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))))"},
    {"type T={x:T,read,}", "unexpected_token@12:16", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))))"},
    {"type T={x:T;write;}", "unexpected_token@12:17", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))))"},
    {"type T={[K]:V,read}", "unexpected_token@14:18", "(Chunk (TypeAliasStat (TableType (TypeIndexer (TypeReference) (TypeReference)) (ErrorType))))"},
    {"type T={['k']:V;write}", "unexpected_token@16:21", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))))"},
    {"type T={read x:T,write}", "unexpected_token@17:22", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))))"},
    {"type T={write [K]:V;read}", "unexpected_token@20:24", "(Chunk (TypeAliasStat (TableType (TypeIndexer (TypeReference) (TypeReference)) (ErrorType))))"},
    {"type T={x:T,read read y:U}", "unexpected_token@12:16 expected_token[}]@17:17 unexpected_token@17:21 expected_token[arguments]@25:25 unexpected_token@25:26", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))) (ErrorStat (NameExpr)) (CallStat (MethodCallExpr (NameExpr))) (ErrorStat))"},
    {"type T={x:T,read-- c\n]}", "unexpected_token@12:16 expected_token[}]@21:21 unexpected_token@21:23", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))) (ErrorStat))"},
    {"type T={x:T,write?}", "unexpected_token@12:17 unexpected_token@17:18", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType) (ErrorExpr))))"},
    {"type T={x:T,read|", "unexpected_token@12:16 unexpected_token@16:17 expected_token[}]@17:17", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType) (ErrorExpr))))"},
    {"type T={x:T,write end", "unexpected_token@12:17 expected_token[}]@18:18 unexpected_token@18:21", "(Chunk (TypeAliasStat (TableType (TypeProperty (TypeReference)) (ErrorType))) (ErrorStat))"},
    {"local x:{x:T,read}=v", "unexpected_token@13:17", "(Chunk (LocalStat (Param (TableType (TypeProperty (TypeReference)) (ErrorType))) (NameExpr)))"},
    {"function f(x:{x:T,write}) end", "unexpected_token@18:23", "(Chunk (FunctionStat (NameExpr) (FunctionBody (Param (TableType (TypeProperty (TypeReference)) (ErrorType))) (Block))))"},
    {"function f():{x:T,read} end", "unexpected_token@18:22", "(Chunk (FunctionStat (NameExpr) (FunctionBody (ReturnTypeList (TableType (TypeProperty (TypeReference)) (ErrorType))) (Block))))"},
    {"return x::{x:T,write}", "unexpected_token@15:20", "(Chunk (ReturnStat (TypeAssertionExpr (NameExpr) (TableType (TypeProperty (TypeReference)) (ErrorType)))))"},
    {"type T=Box<{x:T,read}>", "unexpected_token@16:20", "(Chunk (TypeAliasStat (TypeReference (TableType (TypeProperty (TypeReference)) (ErrorType)))))"},
}

local function check(bytes, expectedDiagnostics, expectedTree)
    local source = Source.new(bytes)
    local tree, reports = parse(source)
    assert(syntax.print(tree, source) == bytes, bytes)
    local violations = syntax.check(tree, source)
    assert(#violations == 0, bytes .. ": " .. table.concat(violations, ", "))
    local formatted = {}
    for _, diag in ipairs(reports) do
        local code = diag.code == "expected_token" and (diag.code .. "[" .. diag.detail .. "]") or diag.code
        formatted[#formatted + 1] = ("%s@%d:%d"):format(code, diag.first, diag.limit)
    end
    assert(#reports > 0 and table.concat(formatted, " ") == expectedDiagnostics,
        bytes .. ": " .. table.concat(formatted, " ") .. " != " .. expectedDiagnostics)
    assert(syntax.compact(tree) == expectedTree, bytes .. ": " .. syntax.compact(tree))
end

for _, case in ipairs(cases) do
    check(case[1], case[2], case[3])
    check(case[1], case[2], case[3])
end
print(#cases .. " exact recovery cases passed twice")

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

local tested = 0
local function check(bytes, rejection)
    local source = Source.new(bytes)
    local tree, diagnostics = parse(source)
    assert(syntax.print(tree, source) == bytes, bytes)
    assert(#syntax.check(tree, source) == 0, bytes)
    assert((#diagnostics > 0) == not not rejection, bytes
        .. (diagnostics[1] and ": " .. diagnostics[1].code .. " " .. tostring(diagnostics[1].detail) or ""))
    tested = tested + 1
    return tree.children[1], tree
end

local cases = {
    {"A", "TypeReference"}, {"M.T", "TypeReference"}, {"nil", "TypeReference"},
    {"Box<>", "TypeReference"}, {"Box<T>", "TypeReference"}, {"Box<T, U>", "TypeReference"},
    {"Box<Box<Box<T>>>", "TypeReference"}, {"Box<<T>(T) -> T>", "TypeReference"},
    {"F<(T)>", "TypeReference"}, {"F<(T)?>", "TypeReference"},
    {"F<(T) | A>", "TypeReference"}, {"F<()>", "TypeReference"},
    {"F<(T, U)>", "TypeReference"}, {"F<(T, U...)>", "TypeReference"},
    {"F<...T>", "TypeReference"}, {"F<T...>", "TypeReference"},
    {"true", "SingletonType"}, {"false", "SingletonType"}, {'"é"', "SingletonType"},
    {"[=[test]=]", "SingletonType"}, {[["\xFF\000"]], "SingletonType"},
    {"typeof(x + a[1]:x(2))", "TypeofType"}, {"typeof(if x then y else z)", "TypeofType"},
    {"typeof(\96foo{x}\96)", "TypeofType"}, {"typeof(function() return true end)", "TypeofType"},
    {"{}", "TableType"}, {"{A}", "TableType"}, {"{read A}", "TableType"},
    {"{a: A; b: B,}", "TableType"}, {"{read: nil, write: false}", "TableType"},
    {"{read field: A, write [string]: B, ['s']: C}", "TableType"},
    {"{[('s' | 't')]: A}", "TableType"},
    {"(A)", "GroupedType"}, {"((A))", "GroupedType"},
    {"A?", "UnionType"}, {"A???", "UnionType"}, {"A | B? | C", "UnionType"},
    {"| A", "UnionType"}, {"| A | B", "UnionType"}, {"(A & B) | C", "UnionType"},
    {"A & B", "IntersectionType"}, {"& A", "IntersectionType"}, {"& A & B", "IntersectionType"},
    {"(A | B) & C", "IntersectionType"}, {"(A?) & B", "IntersectionType"},
    {"() -> ()", "FunctionType"}, {"(a: A, B) -> (A, B)", "FunctionType"},
    {"(A, ...B) -> ...A", "FunctionType"}, {"(...A) -> B...", "FunctionType"},
    {"<T, P...>(x: T, P...) -> (T, P...)", "FunctionType"},
    {"(A) -> (B) -> (C) -> D", "FunctionType"}, {"() -> (A) | B", "FunctionType"},
    {"() -> (A) -> B?", "FunctionType"},
}
for _, item in ipairs(cases) do
    local spelling, kind = item[1], item[2]
    local alias = check("type Result = " .. spelling)
    assert(alias.kind == "TypeAliasStat" and alias.value.kind == kind, spelling)
    local binding = check("local typed: " .. spelling .. " = value")
    assert(binding.names[1].annotation.kind == kind, spelling)
end

local src = "export type Alias<A, B = X, P... = (A), Q... = ...B> = M.Ref<B, P..., Q...>"
local alias = check(src)
local params = alias.generics.parameters
local source = Source.new(src)
local function text(token) return source:slice(token.first, token.limit) end
assert(text(alias.name) == "Alias" and text(alias.exported) == "export")
assert(#params == 4 and text(params[1].name) == "A" and not params[1].default)
assert(text(params[2].name) == "B" and text(params[2].default.name) == "X")
assert(text(params[3].name) == "P" and text(params[3].dots) == "..." and params[3].default.kind == "TypePack")
assert(text(params[4].name) == "Q" and params[4].default.kind == "VariadicTypePack")
assert(text(alias.value.prefix) == "M" and #alias.value.arguments == 3)
local tableType = check("type R = {read x: A, write ['x-y']: B, [number]: C}").value
assert(tableType.props[1].access and tableType.props[2].access and tableType.indexer and not tableType.array)
assert(check("type R = {X}").value.array.value.kind == "TypeReference")
local fn = check("local function f<T, P...>(a: T, ...: P...): (T, P...) return a, ... end").body
assert(#fn.generics.parameters == 2 and #fn.returns.items == 2)
assert(fn.vararg.annotation.kind == "GenericTypePack" and fn.returns.items[2].kind == "GenericTypePack")
assert(check("function f(...: string): ...string return ... end").body.vararg.annotation.kind == "VariadicTypePack")
assert(check("function f(): () return end").body.returns.items[1] == nil)
assert(check("function f(): (A) | B return end").body.returns.items[1].kind == "UnionType")
assert(check("return x :: (A | B)?").values[1].annotation.kind == "UnionType")
assert(check("type(x)").kind == "CallStat")
assert(check("type = 1").kind == "AssignStat")
assert(check("export.type(x)").kind == "CallStat")
assert(check("local type: type = type").kind == "LocalStat")

local typeFunction = check("type function identity(t) return t end")
assert(typeFunction.kind == "TypeFunctionStat" and not typeFunction.exported)
assert(typeFunction.body.args[1].name.kind == "identifier")
assert(typeFunction.body.body.children[1].kind == "ReturnStat")
local exportedTypeFunction = check("export type function wrap<T>(value: T): T return value end")
assert(exportedTypeFunction.kind == "TypeFunctionStat" and exportedTypeFunction.exported)
assert(#exportedTypeFunction.body.generics.parameters == 1)
assert(exportedTypeFunction.body.returns.items[1].kind == "TypeReference")

local capture = "local x = 1 type function f() return x end"
local captureSource = Source.new(capture)
local captureTree, captureDiagnostics, _, resolution = parse(captureSource, {resolve = true})
local captured = captureTree.children[2].body.body.children[1].values[1]
assert(captured.kind == "NameExpr")
assert(#captureDiagnostics == 1 and captureDiagnostics[1].code == "type_function_outer_local")
assert(captureDiagnostics[1].first == captured.first and captureDiagnostics[1].limit == captured.limit)
assert(resolution.referenceByToken[captured.token].declaration.token == captureTree.children[1].names[1].name)
assert(syntax.print(captureTree, captureSource) == capture)

local attributed = "local f = @native @checked function() return true end"
local expression = check(attributed).values[1]
assert(expression.kind == "FunctionExpr" and #expression.attributes == 2)
for i, spelling in ipairs({"native", "checked"}) do
    local attribute = expression.attributes[i]
    assert(attribute.kind == "Attribute")
    assert(Source.new(attributed):slice(attribute.name.first, attribute.name.limit) == spelling)
end

for _, bytes in ipairs({
    "type T = A | B & C", "type T = A & B?", "type T = ",
    "type T = X<A,>", "type X<A... , B> = A", "type X<A = X, B> = A",
    "type X<P... = A> = A", "type T = {[number]: A, [string]: B}",
    "type T = A...", "type T = ()", "type T = (A, B)",
    "type function () end", "export type function f(t) return t",
    "type function f() break end", "type function f() return ... end",
    "@unknown function f() end", "@native @native function f() end",
    "local f = @unknown function() end", "local f = @checked @checked function() end",
    "local f = @ native function() end", "local f = @native true",
}) do
    check(bytes, true)
end
print(tested .. " focused type cases passed")

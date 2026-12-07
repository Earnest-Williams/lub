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

local cases = 0
local function check(bytes, expected, dialect, captures, acceptSyntax)
    local source = Source.new(bytes)
    local tree, diagnostics, _, names = parse(source, {resolve = true, dialect = dialect})
    assert(#diagnostics == (captures or 0), bytes .. ": " .. (diagnostics[1] and diagnostics[1].code or "no diagnostics"))
    assert(syntax.print(tree, source) == bytes and #syntax.check(tree, source) == 0)
    for _, d in ipairs(diagnostics) do
        assert(d.code == "type_function_outer_local" and source:slice(d.first, d.limit) == d.detail)
        assert(source:slice(d.declarationFirst, d.declarationLimit) == d.detail)
    end
    local refs = {}
    for _, ref in ipairs(names.references) do
        if ref.namespace == "value" then refs[#refs + 1] = ref end
        assert(names.referenceByToken[ref.token] == ref)
        assert(not ref.declaration or ref.declaration.name == ref.name)
    end
    assert(#refs == #expected, bytes .. ": got " .. #refs .. " references, expected " .. #expected)
    for index, want in ipairs(expected) do
        local ref = refs[index]
        assert(ref.name == want[1] and ref.kind == want[2] and ref.forbidden == want[4], bytes .. ": ref " .. index)
        if want[3] then
            assert(ref.declaration and ref.declaration.id == want[3], bytes .. ": wrong binding for ref " .. index)
        else
            assert(not ref.declaration, bytes .. ": global has a local binding")
        end
    end
    if acceptSyntax then
        local _, syntaxOnly, _, absent = parse(source, {dialect = dialect})
        assert(#syntaxOnly == 0 and absent == nil)
    end
    cases = cases + 1
    return names
end

local g, l, u = "global", "local", "upvalue"
for _, dialect in ipairs({"lua51", "luau", "lub"}) do
    check("local x,y = x,y; local x = y; return x,y", {
        {"x",g}, {"y",g}, {"y",l,2}, {"x",l,3}, {"y",l,2},
    }, dialect)
    check("local x=1; do local x=x; x=x+1 end return x", {
        {"x",l,1}, {"x",l,2}, {"x",l,2}, {"x",l,1},
    }, dialect)
    check("local i=1; for i=i,i,i do use(i) end; for i,j in iter(i) do use(i,j) end; return i", {
        {"i",l,1}, {"i",l,1}, {"i",l,1}, {"use",g}, {"i",l,2}, {"iter",g}, {"i",l,1},
        {"use",g}, {"i",l,3}, {"j",l,4}, {"i",l,1},
    }, dialect)
    check("repeat local stop=ready() until stop; return stop", {{"ready",g},{"stop",l,1},{"stop",g}}, dialect)
    check("local a=1; if a then local b=a; use(b) elseif b then use(b) else local b=a end; return b", {
        {"a",l,1},{"a",l,1},{"use",g},{"b",l,2},{"b",g},{"use",g},{"b",g},{"a",l,1},{"b",g},
    }, dialect)
    check("local t; function t.m:f(arg) return self,arg end; function t:g(self) return self end", {
        {"t",l,1},{"self",l,2},{"arg",l,3},{"t",l,1},{"self",l,5},
    }, dialect)
    check("local x,x = 1,2; local f=function() return f end; local function g(g) return g,x end; return x,f,g", {
        {"f",g},{"g",l,5},{"x",u,2},{"x",l,2},{"f",l,3},{"g",l,4},
    }, dialect)
    local info = check("local a; local function f() return function() return f,a end end", {
        {"f",u,2},{"a",u,1},
    }, dialect)
    assert(#info.functions == 3 and #info.functions[1].upvalues == 0)
    assert(info.declarations[1].captured and info.declarations[2].captured)
    for depth = 2, 3 do
        assert(info.functions[depth].upvalues[1] == info.declarations[2])
        assert(info.functions[depth].upvalues[2] == info.declarations[1])
        assert(#info.functions[depth].upvalues == 2)
    end
end

check("local x; type function f() return x end", {{"x",u,2,true}}, "luau", 1, true)
check("local x; type function f() local function h() return x end return h() end",
    {{"x",u,2,true},{"h",l,3}}, "luau", 1)
check("type function f(p) local x=p; local function g() return x,p end return g() end",
    {{"p",l,2},{"x",u,3},{"p",u,2},{"g",l,4}}, "luau")
check("local x; type function f(p) local x=x; return x,p end",
    {{"x",u,2,true},{"x",l,4},{"p",l,3}}, "lub", 1)
check("type function f(p) type function nested() return p end local function h() return p end return h() end",
    {{"p",u,2,true},{"p",u,2},{"h",l,4}}, "luau", 1)
check("local x; type function f(p: typeof(x)): typeof(x) return p end", {
    {"x",u,2,true},{"x",u,2,true},{"p",l,3},
}, "luau", 2)
check("local f; local function f(p: typeof(f)) return f,p end", {{"f",l,1},{"f",u,2},{"p",l,3}}, "luau")
check("type function f() return x end", {{"x",g}}, "luau")
check("type function outer(t) return helper(t) end type function helper(t) return t end",
    {{"helper",g},{"t",l,3},{"t",l,4}}, "luau")

local typed = check("type A<T, R = T, P... = ()> = B<R, P...>; type B = Mod.A; return obj.key + obj[ix]", {
    {"obj",g},{"obj",g},{"ix",g},
}, "lub")
local expected = {
    {"T","type","local",3},{"B","type","local",2},{"R","type","local",4},
    {"P","pack","local",5},{"Mod","type_module","global"},{"A","type","global"},
}
local seen = 0
for _, ref in ipairs(typed.references) do
    if ref.namespace ~= "value" then
        seen = seen + 1
        local want = expected[seen]
        assert(ref.name == want[1] and ref.namespace == want[2] and ref.kind == want[3])
        assert((ref.declaration and ref.declaration.id) == want[4])
    end
end
assert(seen == #expected)

local source = Source.new("local = 1; return unknown")
local tree, diagnostics, _, result = parse(source, {resolve = true})
assert(#diagnostics > 0 and #result.declarations == 0 and #result.references == 1)
assert(result.references[1].name == "unknown" and result.references[1].kind == "global")
assert(syntax.print(tree, source) == source.bytes)
print(cases .. " focused lexical resolution cases passed")

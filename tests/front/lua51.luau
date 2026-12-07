local Source, parse, syntax, dialect
if _VERSION == "Luau" then
    Source = require("../../front/source")
    parse = require("../../front/parser")
    syntax = require("../../front/syntax")
    dialect = require("../../front/dialect")
else
    Source = dofile("front/source.luau")
    parse = dofile("front/parser.luau")
    syntax = dofile("front/syntax.luau")
    dialect = dofile("front/dialect.luau")
end

local function check(bytes, span, expected)
    local source = Source.new(bytes)
    local tree, diagnostics = parse(source, {dialect = "lua51"})
    assert(syntax.print(tree, source) == bytes and #syntax.check(tree, source) == 0, bytes)
    if span then
        local first, last = assert(bytes:find(span, 1, true))
        assert(#diagnostics == 1, bytes .. ": " .. #diagnostics)
        assert(diagnostics[1].code == (expected or "dialect_unsupported"), bytes)
        assert(diagnostics[1].first == first - 1 and diagnostics[1].limit == last, bytes)
    else
        assert(#diagnostics == 0, bytes .. (diagnostics[1] and ": " .. diagnostics[1].code or ""))
    end
end

local grave = string.char(96)
local unsupported = {
    {"local x: T = nil", ":"},
    {"local function f(x: T) end", ":"},
    {"function f(): T end", ":"},
    {"function f(...: T) end", ":"},
    {"for x: T in it do end", ":"},
    {"for i: T = 1, 2 do end", ":"},
    {"type T = string", "type"},
    {"export type T = string", "type"},
    {"x += 2", "+="},
    {"x //= 2", "//="},
    {"while x do continue end", "continue"},
    {"return if x then 1 else 2", "if"},
    {"return " .. grave .. "simple" .. grave, grave .. "simple" .. grave},
    {"return " .. grave .. "hole {x}" .. grave, grave .. "hole {"},
    {"return 5 // 2", "//"},
    {"@native function f() end", "@"},
    {"function f<T>(x) end", "<"},
    {"return x :: T", "::"},
    {"return 0b101", "0b101"},
    {"return 0B101", "0B101"},
    {"return 1_000", "1_000"},
    {"return 'hello\\z\nworld'", "\\z"},
}
for _, case in ipairs(unsupported) do check(case[1], case[2]) end
local valid = {
    "local a = 1; return a", "return 0x1p2, 0x1P2, 0x1e+2, 1e-2, 007",
    [[return "\x41", "\z ab", "\u{41}", "\q", "\255", "\\x41"]],
    [[return [=[\256]=] ]],
    "local continue, type, export = 1, nil, nil; return continue",
    "local function f(...) return ... end; return f(1)", "return ...",
    "for i = 1, 3 do if i == 2 then break end end",
    "local function f() return function(...) return ... end end",
    "return '\\z  x'",
}
for _, bytes in ipairs(valid) do check(bytes) end
check([[return "\256"]], "\\256", "malformed_escape")
check("return function() return ... end", "...", "unexpected_token")
for _, entry in ipairs({
    {"a.lua", "", "lua51"}, {"a.luau", "", "luau"}, {"a.lub", "", "lub"},
    {"a.lua", "--!lub", "lub"},
    {"a.lub", "--!lua51\nreturn 1", "lua51"}, {"a.luau", "--!lua51\r\nreturn 1", "lua51"},
    {"a.luau", " \n--!lua51", "luau"}, {"a.luau", "--!lua51-extra", "luau"},
    {"a.luau", "--!lua51", "lua51"}, {"a.lua.bak", "", "luau"},
}) do
    assert(dialect.dialect_for(entry[1], Source.new(entry[2])) == entry[3], entry[1])
end
for _, bytes in ipairs({"return 0x1.2", "return 0x1.2p2", "return 0x1p-2"}) do
    local source = Source.new(bytes)
    local tree, diagnostics = parse(source, {dialect = "lua51"})
    assert(syntax.print(tree, source) == bytes and #syntax.check(tree, source) == 0, bytes)
    assert(#diagnostics > 0 and diagnostics[1].code ~= "dialect_unsupported", bytes)
end
print((#unsupported + #valid + 15) .. " Lua 5.1 dialect and span cases passed")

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

local function check(bytes, dialect, expected)
    local source = Source.new(bytes)
    local tree, diagnostics = parse(source, {dialect = dialect})
    assert(syntax.print(tree, source) == bytes and #syntax.check(tree, source) == 0, bytes)
    assert(#diagnostics == #expected, bytes .. ": " .. #diagnostics)
    for i, entry in ipairs(expected) do
        local got = diagnostics[i]
        assert(got.code == entry[1] and source:slice(got.first, got.limit) == entry[2], bytes)
    end
end

for _, entry in ipairs({
    {'"\\x"', "\\x"}, {'"\\xf"', "\\xf"}, {'"\\xZ0"', "\\x"}, {'"\\u"', "\\u"}, {'"\\u{}"', "\\u{}"},
    {'"\\u{110000}"', "\\u{110000}"}, {'"\\u{00000000000000000}"', "\\u{00000000000000000}"},
    {'"\\256"', "\\256"}, {"`\\x`", "\\x"}, {"`\\xg{1}`", "\\x"},
    {"`a{1}\\u{}`", "\\u{}"}, {"`a{1}\\u{110000}{2}z`", "\\u{110000}"}, {"`\\256{1}a`", "\\256"},
}) do
    check("return " .. entry[1], "luau", {{"malformed_escape", entry[2]}})
end
check('return "\\xg\\u{}\\256"', "luau",
    {{"malformed_escape", "\\x"}, {"malformed_escape", "\\u{}"}, {"malformed_escape", "\\256"}})
check('return "\\xg\\u{}\\256"', "lua51", {{"malformed_escape", "\\256"}})
check('return "\\\\x \\xFF \\u{10ffff} \\2556 \\q"', "luau", {})
check("return `a\\u{7B}{1}b\\xFF{2}\\255`", "luau", {})
check("return 0x1p4", "luau", {{"malformed_number", "0x1p4"}})
check("return 0x1p4", "lua51", {})
check("return [[x[[y]]", "lua51", {{"nested_long_bracket", "[[x[[y]]"}})
check("--[[x[[y]]", "lua51", {{"nested_long_bracket", "--[[x[[y]]"}})
check("return [[x[[y]]", "luau", {})
check("--[[x[[y]]", "luau", {})

for _, dialect in ipairs({"luau", "lua51"}) do
    for _, newline in ipairs({"\r", "\r\n", "\n"}) do
        check('return "a\\' .. newline .. 'b"', dialect, {})
    end
    check("#!/usr/bin/env lua\nreturn 1", dialect, {})
    check("#!/usr/bin/env lua", dialect, {})
end
check('return "a\\\n\rb"', "lua51", {})
local split = 'return "a\\\n\rb"'
local source = Source.new(split)
local tree, diagnostics = parse(source)
assert(#diagnostics > 0 and diagnostics[1].code == "unterminated_string")
assert(syntax.print(tree, source) == split and #syntax.check(tree, source) == 0)

print("dialect-specific literal syntax and spans passed")

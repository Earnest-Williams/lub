-- Round-trip test for the stub parser.
-- With the current flat Chunk, printing should reproduce the input exactly.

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

local function roundtrip(bytes)
    local source = Source.new(bytes)
    local tree, diags = parse(source, {})
    local printed = syntax.print(tree, source)
    assert(printed == bytes, "round-trip failed")
    assert(#diags == 0)
    return true
end

roundtrip("local x = 1")
roundtrip("function f() return 1 end")
roundtrip("-- comment\nlocal y = 'hello'")
roundtrip("")
print("roundtrip stub tests passed")

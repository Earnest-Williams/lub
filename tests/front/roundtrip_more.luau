-- Broader round-trip coverage for the stub parser.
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
    "local x = 1",
    "function f() return 1 end",
    "-- comment\nlocal y = 'hello'",
    "",
    "local a, b = 1, 2",
    "if true then print(1) end",
    "for i = 1, 10 do print(i) end",
    "return `simple`",
    "return `a{1}b`",
    "local s = `hello {name}`",
}

local passed = 0
for _, bytes in ipairs(cases) do
    local source = Source.new(bytes)
    local tree, diags = parse(source, {})
    local printed = syntax.print(tree, source)
    assert(printed == bytes, "round-trip failed for: " .. bytes)
    assert(#diags == 0, "unexpected diagnostic for: " .. bytes)
    local violations = syntax.check(tree, source)
    assert(#violations == 0, "invariant violations: " .. table.concat(violations, "; "))
    -- Basic location sanity: root should have a span when it has children
    if tree.first and tree.limit and #bytes > 0 then
        assert(tree.limit <= #bytes, "root limit exceeds source length")
    end
    passed = passed + 1
end
print(passed .. " round-trip cases passed")

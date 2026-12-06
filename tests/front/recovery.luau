-- Recovery tests: broken statement followed by a valid suffix.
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

local function firstDiagAtOrAfter(diags, pos)
    if #diags == 0 then return true end
    return diags[1].first >= pos
end

local function check(bytes, brokenStart)
    local source = Source.new(bytes)
    local tree, diags = parse(source, {})
    local printed = syntax.print(tree, source)
    assert(printed == bytes, "round-trip failed for recovery case")
    assert(firstDiagAtOrAfter(diags, brokenStart), "first diagnostic too early")
end

-- Valid prefix, broken statement, valid suffix
check("local x = 1\ndo\nlocal y = 2", 12)          -- incomplete do
check("if true then\nelse\nend", 0)                 -- empty if is fine
check("while true do\nprint(1)", 0)                 -- incomplete while
check("function f()\nreturn 1", 0)                  -- incomplete function
check("repeat\nprint(1)", 0)                        -- incomplete repeat
check("for i = 1, 10 do\nprint(i)", 0)              -- incomplete for

print("recovery tests with valid suffix passed")

-- Dialect tests: Luau-only constructs produce diagnostics only in lua51 mode.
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

local function hasDialect(diags, feature)
    for _, d in ipairs(diags) do
        if d.code == "dialect_unsupported" and d.detail == feature then return true end
    end
    return false
end

local function check(bytes, feature)
    -- Luau mode: no dialect diagnostic
    local _, diagsLuau = parse(Source.new(bytes), {dialect = "luau"})
    assert(not hasDialect(diagsLuau, feature), "unexpected dialect diagnostic in luau mode for " .. bytes)

    -- Lua 5.1 mode: diagnostic present
    local tree, diags51 = parse(Source.new(bytes), {dialect = "lua51"})
    assert(hasDialect(diags51, feature), "missing dialect diagnostic in lua51 mode for " .. bytes)

    -- Still round-trips
    local printed = syntax.print(tree, Source.new(bytes))
    assert(printed == bytes, "round-trip broken under dialect for " .. bytes)
end

check("continue", "continue")
check("return `hello`", "interpolated_string")
check("return 1 // 2", "compound_or_floor_div")
check("x += 1", "compound_assignment")
check("return @native function() end", "attribute")
check("type function f() end", "type_function")
check("export type function f() end", "type_function")

local source = Source.new("return 1")
for _, accepted in ipairs({{}, {dialect = "luau"}, {dialect = "lua51"}, {dialect = "lub"}}) do
    local _, diagnostics = parse(source, accepted)
    assert(#diagnostics == 0)
end
for _, rejected in ipairs({"Lua", "lua54", "", false, 51, {}}) do
    local ok, err = pcall(parse, source, {dialect = rejected})
    assert(not ok and tostring(err):find("unknown parser dialect", 1, true))
end

print("dialect tests passed")

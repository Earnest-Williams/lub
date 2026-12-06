-- Round-trip test that accepts file arguments.
-- Usage: luau tests/front/roundtrip.luau file1.luau file2.lua ...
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

local function readFile(path)
    local f = io.open(path, "rb")
    if not f then return nil end
    local bytes = f:read("*a")
    f:close()
    return bytes
end

local total = 0
local passed = 0
local files = arg or {}
for i = 1, #files do
    local path = files[i]
    local bytes = readFile(path)
    if bytes then
        total = total + 1
        local source = Source.new(bytes)
        local tree, diags = parse(source, {})
        local printed = syntax.print(tree, source)
        local violations = syntax.check(tree, source)
        if printed == bytes and #violations == 0 then
            passed = passed + 1
            print("ok  " .. path)
        else
            print("FAIL " .. path)
            if printed ~= bytes then print("  round-trip mismatch") end
            for _, v in ipairs(violations) do print("  " .. v) end
        end
    else
        print("cannot read " .. path)
    end
end
print(string.format("%d/%d files round-tripped with zero violations", passed, total))

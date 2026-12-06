-- Location sanity tests.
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

local function checkSpan(bytes)
    local source = Source.new(bytes)
    local tree = parse(source, {})
    assert(tree.first ~= nil and tree.limit ~= nil, "root missing span for: " .. bytes)
    assert(tree.limit <= #bytes, "root limit exceeds source for: " .. bytes)
    -- Every node should have a span
    local function visit(n)
        if n.tag == "node" then
            if n.first and n.limit then
                assert(n.first <= n.limit, "inverted span in " .. n.kind)
            end
            for _, c in ipairs(n.children or {}) do visit(c) end
        end
    end
    visit(tree)
end

checkSpan("return 1")
checkSpan("local x = 1")
checkSpan("if true then end")
checkSpan("a.b")
print("location sanity tests passed")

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

return function(label, bytes)
    local source = Source.new(bytes)
    local parsed, tree = pcall(parse, source, {dialect = "luau"})
    if not parsed then
        print("FAIL " .. label .. ": " .. tostring(tree))
        return false
    end
    local violations = syntax.check(tree, source)
    if #violations > 0 then
        print("FAIL " .. label .. ": " .. table.concat(violations, "; "))
        return false
    end
    if syntax.print(tree, source) ~= bytes then
        print("FAIL " .. label .. ": bytes changed")
        return false
    end
    print("ok  " .. label)
    return true
end

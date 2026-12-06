-- Parser stub for step 2.
-- Currently returns a flat Chunk of all tokens so printing and checking
-- can be exercised before real structure exists.

local tokens, syntax
if _VERSION == "Luau" then
    tokens = require("./tokens")
    syntax = require("./syntax")
else
    tokens = dofile("front/tokens.luau")
    syntax = dofile("front/syntax.luau")
end

local function parse(source, options)
    options = options or {}
    local tokenList = tokens(source)
    local chunk = syntax.node("Chunk", tokenList)
    return chunk, {}
end

return parse

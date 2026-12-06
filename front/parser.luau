-- Parser stub for step 2.
-- Currently returns a flat Chunk of all tokens so printing and checking
-- can be exercised before real structure exists.

local tokensMod, syntax
if _VERSION == "Luau" then
    tokensMod = require("./tokens")
    syntax = require("./syntax")
else
    tokensMod = dofile("front/tokens.luau")
    syntax = dofile("front/syntax.luau")
end

local function parse(source, options)
    options = options or {}
    local raw = tokensMod(source)
    local children = {}
    for _, rawTok in ipairs(raw) do
        children[#children + 1] = syntax.token(
            rawTok.kind,
            rawTok.first,
            rawTok.limit,
            rawTok.leading,
            rawTok.diagnostic
        )
    end
    local chunk = syntax.node("Chunk", children)
    return chunk, {}
end

return parse

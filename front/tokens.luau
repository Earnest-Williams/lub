-- Tokens with leading trivia attached.
-- Every trivia token is moved into the `leading` list of the next real token.
-- The final eof token receives any trailing trivia.

local Source, lex
if _VERSION == "Luau" then
    Source = require("./source")
    lex = require("./lexer")
else
    Source = dofile("front/source.luau")
    lex = dofile("front/lexer.luau")
end

local function isTrivia(kind)
    return kind == "whitespace" or kind == "line_comment" or kind == "long_comment" or kind == "shebang"
end

return function(source, dialect)
    local nextRaw = lex(source, dialect)
    local tokens = {}
    local pending = {}

    while true do
        local raw = nextRaw()
        if not raw then break end

        if isTrivia(raw.kind) then
            pending[#pending + 1] = raw
        else
            raw.leading = pending
            pending = {}
            tokens[#tokens + 1] = raw
            if raw.kind == "eof" then break end
        end
    end

    -- Any leftover trivia goes on eof (should already be handled)
    if #pending > 0 and #tokens > 0 then
        local eof = tokens[#tokens]
        if eof.kind == "eof" then
            for _, t in ipairs(pending) do
                eof.leading[#eof.leading + 1] = t
            end
        end
    end

    return tokens
end

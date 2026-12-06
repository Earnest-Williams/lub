-- Lexer for the union of Lua 5.1, Lua 5.4 and Luau tokens, except Luau's
-- interpolated strings. Offsets in emitted tokens are zero-based, half-open.
-- Every byte belongs to exactly one token; problems are diagnostics, never
-- errors, so the stream is lossless.
local trivia
if _VERSION == "Luau" then
    trivia = require("./trivia")
else
    trivia = dofile("front/trivia.luau")
end

local keywords = {}
for word in string.gmatch("and break do else elseif end false for function if in local nil not or repeat return then true until while", "%S+") do
    keywords[word] = true
end
-- Longest match first. Lua 5.4 adds // :: << >> & | ~; Luau adds compound
-- assignment, -> for function types, ? for optional types and @ for attributes.
local compound = {}
for word in string.gmatch("... //= ..= .. == ~= <= >= // :: << >> += -= *= /= %= ^= ->", "%S+") do
    compound[word] = true
end
local symbols = "+-*/%^#=<>;:,().{}[]&|~?@"

local function space(byte)
    return byte == 32 or (byte ~= nil and byte >= 9 and byte <= 13)
end

-- Return the level of a long bracket opening at 1-based index `opener`
-- (the first "["), or nil if no long bracket opens there.
local function longLevel(bytes, opener)
    local cursor = opener + 1
    while string.byte(bytes, cursor) == 61 do
        cursor = cursor + 1
    end
    if string.byte(bytes, cursor) == 91 then
        return cursor - opener - 1, cursor
    end
    return nil, cursor
end

local function longString(bytes, first)
    local level, second = longLevel(bytes, first + 1)
    local close = "]" .. string.rep("=", level) .. "]"
    local _, last = string.find(bytes, close, second + 1, true)
    if last then
        return last
    end
    return #bytes, "unterminated_long_string"
end

-- Lua reads a numeral greedily (digits, '.', exponent signs) and then
-- validates it, so "1..2" and "3x" are one malformed token. Luau also allows
-- '_' separators and 0b binary literals.
local function numeral(bytes, first)
    local start = first + 1
    local exponent = "[Ee]"
    local prefix = string.lower(string.sub(bytes, start, start + 1))
    if prefix == "0x" then
        exponent = "[Pp]"
    end
    local cursor = start
    while true do
        local char = string.sub(bytes, cursor, cursor)
        local sign = string.sub(bytes, cursor + 1, cursor + 1)
        if string.find(char, exponent) and (sign == "+" or sign == "-") then
            cursor = cursor + 2
        elseif char ~= "" and string.find(char, "[%w_.]") then
            cursor = cursor + 1
        else
            break
        end
    end
    local text = string.gsub(string.sub(bytes, start, cursor - 1), "_", "")
    local valid = string.find(text, "^%d+%.?%d*$") or string.find(text, "^%.%d+$")
        or string.find(text, "^%d+%.?%d*[Ee][+-]?%d+$") or string.find(text, "^%.%d+[Ee][+-]?%d+$")
        or string.find(text, "^0[Xx]%x+%.?%x*$") or string.find(text, "^0[Xx]%.%x+$")
        or string.find(text, "^0[Xx]%x+%.?%x*[Pp][+-]?%d+$") or string.find(text, "^0[Xx]%.%x+[Pp][+-]?%d+$")
        or string.find(text, "^0[Bb][01]+$")
    return cursor - 1, not valid and "malformed_number" or nil
end

local function quoted(bytes, first)
    local quote = string.byte(bytes, first + 1)
    local cursor = first + 1
    while cursor < #bytes do
        local byte = string.byte(bytes, cursor + 1)
        if byte == quote then
            return cursor + 1
        elseif byte == 10 or byte == 13 then
            break
        elseif byte == 92 then
            local escaped, following = string.byte(bytes, cursor + 2, cursor + 3)
            cursor = math.min(cursor + 2, #bytes)
            if (escaped == 13 and following == 10) or (escaped == 10 and following == 13) then
                cursor = cursor + 1
            elseif escaped == 122 then
                -- \z skips the following whitespace, newlines included.
                while space(string.byte(bytes, cursor + 1)) do
                    cursor = cursor + 1
                end
            end
        else
            cursor = cursor + 1
        end
    end
    return cursor, "unterminated_string"
end

local function scan(source, first)
    local bytes = source.bytes
    if first == #bytes then
        return {kind = "eof", first = first, limit = first}
    end
    local skipped = trivia(source, first)
    if skipped then return skipped end

    local start = first + 1
    local char = string.sub(bytes, start, start)
    local kind, limit, diagnostic
    local _
    if string.find(char, "[A-Za-z_]") then
        _, limit = string.find(bytes, "[A-Za-z_][A-Za-z_0-9]*", start)
        kind = keywords[string.sub(bytes, start, limit)] and "keyword" or "identifier"
    elseif string.find(char, "[0-9]") or (char == "." and string.find(string.sub(bytes, start + 1, start + 1), "[0-9]")) then
        kind = "number"
        limit, diagnostic = numeral(bytes, first)
    elseif char == "'" or char == '"' then
        kind = "string"
        limit, diagnostic = quoted(bytes, first)
    elseif char == "`" then
        -- Simple interpolated-string support (full nesting in later commit).
        local cursor = first + 1
        local hasHole = false
        while cursor < #bytes do
            local b = string.byte(bytes, cursor + 1)
            if b == 96 then
                cursor = cursor + 1
                break
            elseif b == 123 then
                hasHole = true
                cursor = cursor + 1
            elseif b == 92 then
                cursor = math.min(cursor + 2, #bytes)
            else
                cursor = cursor + 1
            end
        end
        kind = hasHole and "interp_begin" or "interp_simple"
        limit = cursor
        -- Unterminated if we never saw a closing backtick after the opener
        local closed = cursor > first + 1 and string.byte(bytes, cursor) == 96
        if not closed then
            diagnostic = "unterminated_interpolation"
        end
    elseif char == "[" and longLevel(bytes, start) then
        kind = "long_string"
        limit, diagnostic = longString(bytes, first)
    else
        local width = 1
        for size = 3, 2, -1 do
            if first + size <= #bytes and compound[string.sub(bytes, start, first + size)] then
                width = size
                break
            end
        end
        limit = first + width
        if char == "[" and width == 1 and string.byte(bytes, start + 1) == 61 then
            -- "[=" without a second "[" is an invalid long bracket in Lua.
            kind, diagnostic = "symbol", "invalid_long_bracket"
        elseif width > 1 or string.find(symbols, char, 1, true) then
            kind = "symbol"
        else
            kind, diagnostic = "unrecognized", "unrecognized_byte"
        end
    end
    return {kind = kind, first = first, limit = limit, diagnostic = diagnostic}
end

return function(source)
    local cursor = 0
    return function()
        if cursor > #source.bytes then return nil end
        local token = scan(source, cursor)
        cursor = token.kind == "eof" and cursor + 1 or token.limit
        return token
    end
end

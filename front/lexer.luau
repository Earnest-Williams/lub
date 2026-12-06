-- Lexer for Lua and Luau tokens. Offsets are zero-based, half-open.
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
-- Longest match first. Lua 5.4 adds // :: & | ~; Luau adds compound
-- assignment, -> for function types, ? for optional types and @ for attributes.
local compound = {}
for word in string.gmatch("... //= ..= .. == ~= <= >= // :: += -= *= /= %= ^= ->", "%S+") do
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

local function longString(bytes, first, dialect)
    local level, second = longLevel(bytes, first + 1)
    local close = "]" .. string.rep("=", level) .. "]"
    local closing, last = string.find(bytes, close, second + 1, true)
    local body = string.sub(bytes, second + 1, (closing or #bytes + 1) - 1)
    if dialect == "lua51" then
        if level == 0 and string.find(body, "[[", 1, true) then
            return last or #bytes, "nested_long_bracket"
        end
    else
        local nul = string.find(body, "\0", 1, true)
        if nul then return second + nul - 1, "unterminated_long_string" end
    end
    if last then
        return last
    end
    return #bytes, "unterminated_long_string"
end

-- Lua reads a numeral greedily (digits, '.', exponent signs) and then
-- validates it, so "1..2" and "3x" are one malformed token. Luau also allows
-- '_' separators and 0b binary literals.
local function numeral(bytes, first, dialect)
    local start = first + 1
    local cursor = start
    local mantissa = dialect == "lua51" and "[0-9.]" or "[0-9._]"
    while string.find(string.sub(bytes, cursor, cursor), mantissa) do
        cursor = cursor + 1
    end
    local char = string.sub(bytes, cursor, cursor)
    if char == "e" or char == "E" then
        cursor = cursor + 1
        local sign = string.sub(bytes, cursor, cursor)
        if sign == "+" or sign == "-" then cursor = cursor + 1 end
    end
    while string.find(string.sub(bytes, cursor, cursor), "[A-Za-z0-9_]") do
        cursor = cursor + 1
    end
    local text = string.gsub(string.sub(bytes, start, cursor - 1), "_", "")
    local valid = string.find(text, "^%d+%.?%d*$") or string.find(text, "^%.%d+$")
        or string.find(text, "^%d+%.?%d*[Ee][+-]?%d+$") or string.find(text, "^%.%d+[Ee][+-]?%d+$")
        or string.find(text, "^0[Xx]%x+$") or string.find(text, "^0[Bb][01]+$")
    if not valid and dialect == "lua51" then
        valid = string.find(text, "^0[Xx]%x+[Pp]%d+$")
    end
    return cursor - 1, not valid and "malformed_number" or nil
end

local function escapeEnd(bytes, cursor, dialect)
    local escaped, following = string.byte(bytes, cursor + 2, cursor + 3)
    cursor = math.min(cursor + 2, #bytes)
    if (escaped == 13 and following == 10)
        or (dialect == "lua51" and escaped == 10 and following == 13) then
        return cursor + 1
    end
    if escaped == 122 then
        while space(string.byte(bytes, cursor + 1)) do
            cursor = cursor + 1
        end
    end
    return cursor
end

local function quoted(bytes, first, dialect)
    local quote = string.byte(bytes, first + 1)
    local cursor = first + 1
    while cursor < #bytes do
        local byte = string.byte(bytes, cursor + 1)
        if byte == quote then
            return cursor + 1
        elseif byte == 10 or byte == 13 or (byte == 0 and dialect ~= "lua51") then
            break
        elseif byte == 92 then
            cursor = escapeEnd(bytes, cursor, dialect)
        else
            cursor = cursor + 1
        end
    end
    return cursor, "unterminated_string"
end

local function interpolation(bytes, first, continued, holes)
    local cursor = first + 1
    local lastKind = continued and "interp_end" or "interp_simple"
    local holeKind = continued and "interp_mid" or "interp_begin"
    while cursor < #bytes do
        local byte = string.byte(bytes, cursor + 1)
        if byte == 96 then
            return lastKind, cursor + 1
        elseif byte == 10 or byte == 13 or byte == 0 then
            break
        elseif byte == 123 then
            holes[#holes + 1] = 0
            if string.byte(bytes, cursor + 2) == 123 then
                return holeKind, cursor + 2, "invalid_interpolation_brace"
            end
            return holeKind, cursor + 1
        elseif byte == 92 then
            if string.sub(bytes, cursor + 2, cursor + 3) == "u{" then
                cursor = cursor + 3
            else
                cursor = escapeEnd(bytes, cursor)
            end
        else
            cursor = cursor + 1
        end
    end
    return lastKind, cursor, "unterminated_interpolation"
end

local function scan(source, first, holes, dialect)
    local bytes = source.bytes
    if first == #bytes then
        return {
            kind = "eof", first = first, limit = first,
            diagnostic = #holes > 0 and "unterminated_interpolation" or nil,
        }
    end
    local skipped = trivia(source, first, dialect)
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
        limit, diagnostic = numeral(bytes, first, dialect)
    elseif char == "'" or char == '"' then
        kind = "string"
        limit, diagnostic = quoted(bytes, first, dialect)
    elseif char == "`" then
        kind, limit, diagnostic = interpolation(bytes, first, false, holes)
    elseif char == "}" and holes[#holes] == 0 then
        holes[#holes] = nil
        kind, limit, diagnostic = interpolation(bytes, first, true, holes)
    elseif char == "[" and longLevel(bytes, start) then
        kind = "long_string"
        limit, diagnostic = longString(bytes, first, dialect)
    else
        local depth = holes[#holes]
        if depth then
            if char == "{" then
                holes[#holes] = depth + 1
            elseif char == "}" then
                holes[#holes] = depth - 1
            end
        end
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

return function(source, dialect)
    local cursor = 0
    local holes = {}
    return function()
        if cursor > #source.bytes then return nil end
        local token = scan(source, cursor, holes, dialect)
        cursor = token.kind == "eof" and cursor + 1 or token.limit
        return token
    end
end

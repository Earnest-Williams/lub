-- Read one run of whitespace or one comment at a lexer token boundary.
-- The caller owns the cursor. A nil result leaves it at the next token.
local function scan(source, offset, dialect)
    local bytes = source.bytes
    local start = offset + 1
    local byte = string.byte(bytes, start)
    if byte == 32 or (byte and byte >= 9 and byte <= 13) then
        local limit = start
        while true do
            byte = string.byte(bytes, limit + 1)
            if byte ~= 32 and not (byte and byte >= 9 and byte <= 13) then
                break
            end
            limit = limit + 1
        end
        return {kind = "whitespace", first = offset, limit = limit}
    end

    if offset == 0 and byte == 35
        and (dialect == "lua51" or (#bytes > 2 and string.byte(bytes, 2) == 33)) then
        local newline = string.find(bytes, "\n", 2, true)
        return {kind = "shebang", first = offset, limit = newline and newline - 1 or #bytes}
    end

    if string.sub(bytes, start, start + 1) ~= "--" then
        return nil
    end
    local opener = start + 2
    if string.byte(bytes, opener) == 91 then
        local cursor = opener + 1
        while string.byte(bytes, cursor) == 61 do
            cursor = cursor + 1
        end
        if string.byte(bytes, cursor) == 91 then
            local level = cursor - opener - 1
            local close = "]" .. string.rep("=", level) .. "]"
            local closing, last = string.find(bytes, close, cursor + 1, true)
            local diagnostic = not last and "unterminated_long_comment" or nil
            local body = string.sub(bytes, cursor + 1, (closing or #bytes + 1) - 1)
            if dialect == "lua51" then
                if level == 0 and string.find(body, "[[", 1, true) then
                    diagnostic = "nested_long_bracket"
                end
            else
                local nul = string.find(body, "\0", 1, true)
                if nul then
                    last, diagnostic = cursor + nul - 1, "unterminated_long_comment"
                end
            end
            return {kind = "long_comment", first = offset, limit = last or #bytes, diagnostic = diagnostic}
        end
    end
    local newline = string.find(bytes, "[\r\n]", opener)
    return {kind = "line_comment", first = offset, limit = newline and newline - 1 or #bytes}
end

return scan

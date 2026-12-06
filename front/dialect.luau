local function dialect_for(path, source)
    local first = source.bytes:match("^[^\r\n]*")
    if path:sub(-4) == ".lua" or first == "--!lua51" then
        return "lua51"
    end
    return "luau"
end

local function hex(byte)
    if byte == nil then return nil end
    if byte >= 48 and byte <= 57 then return byte - 48 end
    if byte >= 65 and byte <= 70 then return byte - 55 end
    if byte >= 97 and byte <= 102 then return byte - 87 end
    return nil
end

local function digit(byte)
    return byte ~= nil and byte >= 48 and byte <= 57
end

local function literal_diagnostics(token, source, report, dialect)
    local lua51 = dialect == "lua51"
    if token.kind == "number" then
        if not lua51 then return end
        local spelling = source:slice(token.first, token.limit):lower()
        if spelling:sub(1, 2) == "0b" or spelling:find("_", 1, true)
            or (spelling:sub(1, 2) == "0x" and spelling:find("[.]"))
            or spelling:match("^0x%x+p[+-]") then
            report("dialect_unsupported", token, "numeral")
        end
        return
    end

    local kind = token.kind
    if kind ~= "string" and (lua51 or (kind ~= "interp_simple" and kind ~= "interp_begin"
        and kind ~= "interp_mid" and kind ~= "interp_end")) then
        return
    end

    local bytes = source.bytes
    local last = token.limit
    if token.diagnostic == "invalid_interpolation_brace" then
        last = last - 2
    elseif token.diagnostic ~= "unterminated_interpolation" and token.diagnostic ~= "unterminated_string" then
        last = last - 1
    end
    local at = token.first + 2
    while at < last do
        if bytes:byte(at) ~= 92 then
            at = at + 1
        else
            local slash = at
            local escaped = bytes:byte(at + 1)
            at = at + 2
            local detail
            if digit(escaped) then
                local value = escaped - 48
                for _ = 1, 2 do
                    local nextDigit = at <= last and bytes:byte(at) or nil
                    if not digit(nextDigit) then break end
                    value = value * 10 + nextDigit - 48
                    at = at + 1
                end
                if value > 255 then detail = "decimal escape exceeds 255" end
            elseif escaped == 122 and lua51 then
                while at <= last do
                    local space = bytes:byte(at)
                    if space == 10 or space == 13 then
                        report("dialect_unsupported", {first = slash - 1, limit = slash + 1}, "escape_skips_newline")
                        break
                    end
                    if space ~= 32 and (space < 9 or space > 13) then break end
                    at = at + 1
                end
            elseif escaped == 0 and not lua51 then
                detail = "NUL after backslash"
            elseif escaped == 120 and not lua51 then
                for _ = 1, 2 do
                    if at > last or not hex(bytes:byte(at)) then
                        detail = "hexadecimal escape requires two digits"
                        break
                    end
                    at = at + 1
                end
            elseif escaped == 117 and not lua51 then
                if at > last or bytes:byte(at) ~= 123 then
                    detail = "Unicode escape requires braces"
                else
                    at = at + 1
                    local value, digits = 0, 0
                    while at <= last do
                        local nextDigit = hex(bytes:byte(at))
                        if nextDigit == nil then break end
                        if value <= 0x10ffff then value = value * 16 + nextDigit end
                        digits = digits + 1
                        at = at + 1
                    end
                    local closed = at <= last and bytes:byte(at) == 125
                    if closed then at = at + 1 end
                    if digits == 0 or not closed then
                        detail = "Unicode escape requires hexadecimal digits and a closing brace"
                    elseif value > 0x10ffff or digits > 16 then
                        detail = "Unicode escape out of range"
                    end
                end
            end
            if detail then report("malformed_escape", {first = slash - 1, limit = at - 1}, detail) end
        end
    end
end

return {dialect_for = dialect_for, literal_diagnostics = literal_diagnostics}

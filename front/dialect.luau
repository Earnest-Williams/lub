local function dialect_for(path, source)
    local first = source.bytes:match("^[^\r\n]*")
    if path:sub(-4) == ".lua" or first == "--!lua51" then
        return "lua51"
    end
    return "luau"
end

local function literal_diagnostics(token, source, report)
    if token.kind == "number" then
        local spelling = source:slice(token.first, token.limit):lower()
        if spelling:sub(1, 2) == "0b" or spelling:find("_", 1, true)
            or (spelling:sub(1, 2) == "0x" and spelling:find("[.]"))
            or spelling:match("^0x%x+p[+-]") then
            report("dialect_unsupported", token, "numeral")
        end
    elseif token.kind == "string" then
        local at = token.first + 1
        while at < token.limit do
            local byte = source.bytes:byte(at + 1)
            if byte == 92 then
                local escaped = source.bytes:byte(at + 2)
                if escaped == 122 then
                    local space = source.bytes:sub(at + 3, token.limit):match("^%s*")
                    if space:find("[\r\n]") then
                        report("dialect_unsupported", {first = at, limit = at + 2}, "escape_skips_newline")
                    end
                elseif escaped and escaped >= 48 and escaped <= 57 then
                    local digits = source.bytes:sub(at + 2, math.min(at + 4, token.limit)):match("^%d%d?%d?")
                    if tonumber(digits) > 255 then
                        report("malformed_escape", {first = at, limit = at + 1 + #digits}, "decimal escape exceeds 255")
                    end
                    at = at + #digits - 1
                end
                at = at + 1
            end
            at = at + 1
        end
    end
end

return {dialect_for = dialect_for, literal_diagnostics = literal_diagnostics}

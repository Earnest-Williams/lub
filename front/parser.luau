-- Expression parser (step 3).
-- Precedence climbing. The tree is still lossless: every token appears
-- in exactly one place in the children lists.

local tokensMod, syntax
if _VERSION == "Luau" then
    tokensMod = require("./tokens")
    syntax = require("./syntax")
else
    tokensMod = dofile("front/tokens.luau")
    syntax = dofile("front/syntax.luau")
end

local function text(source, tok)
    if tok.missing then return "" end
    return source:slice(tok.first, tok.limit)
end

local binops = {
    ["or"] = {1, "left"},
    ["and"] = {2, "left"},
    ["<"] = {3, "left"}, [">"] = {3, "left"}, ["<="] = {3, "left"},
    [">="] = {3, "left"}, ["~="] = {3, "left"}, ["=="] = {3, "left"},
    [".."] = {4, "right"},
    ["+"] = {5, "left"}, ["-"] = {5, "left"},
    ["*"] = {6, "left"}, ["/"] = {6, "left"}, ["//"] = {6, "left"}, ["%"] = {6, "left"},
    ["^"] = {8, "right"},
}

local function parse(source, options)
    options = options or {}
    local raw = tokensMod(source)
    local i = 1
    local function peek()
        return raw[i]
    end
    local function advance()
        local t = raw[i]
        i = i + 1
        return t
    end

    local function wrap(rawTok)
        return syntax.token(rawTok.kind, rawTok.first, rawTok.limit, rawTok.leading, rawTok.diagnostic)
    end

    local parseExpr  -- forward

    local function parsePrimary()
        local tok = advance()
        if not tok then return syntax.node("ErrorExpr", {}) end
        local t = text(source, tok)
        if t == "nil" then
            return syntax.node("NilExpr", {wrap(tok)})
        elseif t == "true" then
            return syntax.node("TrueExpr", {wrap(tok)})
        elseif t == "false" then
            return syntax.node("FalseExpr", {wrap(tok)})
        elseif tok.kind == "number" then
            return syntax.node("NumberExpr", {wrap(tok)})
        elseif tok.kind == "string" or tok.kind == "long_string" or tok.kind == "interp_simple" or tok.kind == "interp_begin" then
            return syntax.node("StringExpr", {wrap(tok)})
        elseif t == "..." then
            return syntax.node("VarargExpr", {wrap(tok)})
        elseif tok.kind == "identifier" then
            return syntax.node("NameExpr", {wrap(tok)})
        elseif t == "(" then
            local expr = parseExpr(0)
            local close = advance()
            return syntax.node("ParenExpr", {wrap(tok), expr, wrap(close or tok)})
        elseif t == "{" then
            -- Basic table constructor: consume until matching }
            local children = {wrap(tok)}
            local depth = 1
            while depth > 0 and peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                local nt = text(source, nextTok)
                if nt == "{" then depth = depth + 1
                elseif nt == "}" then depth = depth - 1 end
            end
            return syntax.node("TableExpr", children)
        elseif t == "function" then
            -- function expression: consume until matching end
            local children = {wrap(tok)}
            local depth = 1
            while depth > 0 and peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                local nt = text(source, nextTok)
                if nt == "function" or nt == "if" or nt == "while" or nt == "for" or nt == "do" then
                    depth = depth + 1
                elseif nt == "end" then
                    depth = depth - 1
                end
            end
            return syntax.node("FunctionExpr", children)
        else
            return syntax.node("ErrorExpr", {wrap(tok)})
        end
    end

    local function parseSuffix(left)
        while true do
            local tok = peek()
            if not tok then break end
            local t = text(source, tok)
            if t == "." then
                advance()
                local name = advance()
                left = syntax.node("FieldExpr", {left, wrap(tok), wrap(name or tok)})
            elseif t == "[" then
                advance()
                local index = parseExpr(0)
                local close = advance()
                left = syntax.node("IndexExpr", {left, wrap(tok), index, wrap(close or tok)})
            elseif t == ":" then
                advance()
                local name = advance()
                local args = advance()  -- expect (
                left = syntax.node("MethodCallExpr", {left, wrap(tok), wrap(name or tok), wrap(args or tok)})
            elseif t == "(" then
                advance()
                -- simple call: consume until matching )
                local children = {left, wrap(tok)}
                local depth = 1
                while depth > 0 and peek() do
                    local nextTok = advance()
                    children[#children + 1] = wrap(nextTok)
                    local nt = text(source, nextTok)
                    if nt == "(" then depth = depth + 1
                    elseif nt == ")" then depth = depth - 1 end
                end
                left = syntax.node("CallExpr", children)
            else
                break
            end
        end
        return left
    end

    local function parseUnary()
        local tok = peek()
        if not tok then return parsePrimary() end
        local t = text(source, tok)
        if t == "not" or t == "#" or t == "-" then
            advance()
            local expr = parseUnary()
            return syntax.node("UnaryExpr", {wrap(tok), expr})
        end
        local primary = parsePrimary()
        return parseSuffix(primary)
    end

    parseExpr = function(minPrec)
        local left = parseUnary()
        while true do
            local tok = peek()
            if not tok then break end
            local t = text(source, tok)
            local info = binops[t]
            if not info or info[1] < minPrec then break end
            advance()
            local nextMin = info[2] == "left" and info[1] + 1 or info[1]
            local right = parseExpr(nextMin)
            left = syntax.node("BinaryExpr", {left, wrap(tok), right})
        end
        return left
    end

    local first = raw[1]
    local isReturn = first and text(source, first) == "return"
    if isReturn then advance() end

    local expr = parseExpr(0)
    local rest = {}
    while i <= #raw do
        rest[#rest + 1] = wrap(raw[i])
        i = i + 1
    end

    local children = {}
    if isReturn then
        children[#children + 1] = wrap(first)
    end
    children[#children + 1] = expr
    for _, t in ipairs(rest) do
        children[#children + 1] = t
    end
    local chunk = syntax.node("Chunk", children)
    return chunk, {}
end

return parse

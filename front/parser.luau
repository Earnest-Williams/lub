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
    local dialect = options.dialect or "luau"
    local raw = tokensMod(source)
    local i = 1
    local diagnostics = {}
    local depth = 0
    local NESTING_LIMIT = 200

    local function checkDepth()
        if depth > NESTING_LIMIT then
            diagnostics[#diagnostics + 1] = {
                code = "nesting_too_deep",
                first = raw[i] and raw[i].first or 0,
                limit = raw[i] and raw[i].limit or 0,
            }
            return true
        end
        return false
    end

    local function checkDialect(tok, feature)
        if dialect == "lua51" then
            diagnostics[#diagnostics + 1] = {
                code = "dialect_unsupported",
                first = tok.first,
                limit = tok.limit,
                detail = feature,
            }
        end
    end

    local function peek()
        local token = raw[i]
        if token.kind ~= "eof" then return token end
        return nil
    end
    local function advance()
        local token = peek()
        if token then i = i + 1 end
        return token
    end

    local function wrap(rawTok)
        return syntax.token(rawTok.kind, rawTok.first, rawTok.limit, rawTok.leading, rawTok.diagnostic)
    end

    local function missing(text)
        local at = raw[i].first
        diagnostics[#diagnostics + 1] = {code = "expected_token", first = at, limit = at, detail = text}
        return syntax.missing(text, at)
    end

    local parseExpr  -- forward

    local function parsePrimary()
        local tok = advance()
        if not tok then
            local at = raw[i].first
            diagnostics[#diagnostics + 1] = {code = "expected_expression", first = at, limit = at}
            return syntax.node("ErrorExpr", {syntax.missing("expression", at)})
        end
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
            if tok.kind == "interp_simple" or tok.kind == "interp_begin" then
                checkDialect(tok, "interpolated_string")
            end
            return syntax.node("StringExpr", {wrap(tok)})
        elseif t == "..." then
            return syntax.node("VarargExpr", {wrap(tok)})
        elseif tok.kind == "identifier" then
            return syntax.node("NameExpr", {wrap(tok)})
        elseif t == "(" then
            depth = depth + 1
            if checkDepth() then
                depth = depth - 1
                return syntax.node("ErrorExpr", {wrap(tok)})
            end
            local expr = parseExpr(0)
            local close = advance()
            depth = depth - 1
            local closeTok = close and wrap(close) or missing(")")
            return syntax.node("ParenExpr", {wrap(tok), expr, closeTok})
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
                left = syntax.node("FieldExpr", {left, wrap(tok), name and wrap(name) or missing("name")})
            elseif t == "[" then
                advance()
                local index = parseExpr(0)
                local close = advance()
                local closeTok = close and wrap(close) or missing("]")
                left = syntax.node("IndexExpr", {left, wrap(tok), index, closeTok})
            elseif t == ":" then
                advance()
                local name = advance()
                local args = advance()  -- expect (
                local nameTok = name and wrap(name) or missing("name")
                local argsTok = args and wrap(args) or missing("(")
                left = syntax.node("MethodCallExpr", {left, wrap(tok), nameTok, argsTok})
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
            -- Parse the operand at a precedence that lets ^ bind tighter.
            local expr = parseExpr(7)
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
            if t == "::" then
                advance()
                -- Stub type: accept a name or simple token sequence until we hit a statement boundary
                local typeTok = advance()
                left = syntax.node("TypeAssertionExpr", {left, wrap(tok), typeTok and wrap(typeTok) or missing("type")})
                -- Continue in case of further suffixes, but for the prototype stop here
                break
            end
            local info = binops[t]
            if not info or info[1] < minPrec then break end
            if dialect == "lua51" and (t == "//" or t == "+=" or t == "-=" or t == "*=" or t == "/=" or t == "//=" or t == "%=" or t == "^=" or t == "..=") then
                checkDialect(tok, "compound_or_floor_div")
            end
            advance()
            local nextMin = info[2] == "left" and info[1] + 1 or info[1]
            local right = parseExpr(nextMin)
            left = syntax.node("BinaryExpr", {left, wrap(tok), right})
        end
        return left
    end

    local function parseStatement()
        local tok = peek()
        if not tok then return nil end
        local t = text(source, tok)
        if t == "local" then
            local children = {wrap(advance())}
            -- Consume until we see something that ends the statement or a terminator
            while peek() do
                local nextTok = peek()
                local nt = text(source, nextTok)
                if nt == "end" or nt == "else" or nt == "elseif" or nt == "until" then
                    break
                end
                children[#children + 1] = wrap(advance())
                if nt == ";" then break end
            end
            return syntax.node("LocalStat", children)
        elseif t == "return" then
            local children = {wrap(advance())}
            if peek() then
                local expr = parseExpr(0)
                children[#children + 1] = expr
            end
            return syntax.node("ReturnStat", children)
        elseif t == "break" then
            return syntax.node("BreakStat", {wrap(advance())})
        elseif t == "continue" then
            checkDialect(tok, "continue")
            return syntax.node("ContinueStat", {wrap(advance())})
        elseif t == ";" then
            return syntax.node("EmptyStat", {wrap(advance())})
        elseif t == "type" then
            -- type Name = Type  (basic form)
            local children = {wrap(advance())}
            while peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                if text(source, nextTok) == ";" then break end
                -- Stop at next statement starter for this prototype
                local nt = text(source, nextTok)
                if nt == "end" or nt == "else" or nt == "elseif" or nt == "until" then
                    i = i - 1
                    children[#children] = nil
                    break
                end
            end
            return syntax.node("TypeAliasStat", children)
        elseif t == "export" then
            -- export type ... (consume similarly)
            local children = {wrap(advance())}
            while peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                if text(source, nextTok) == ";" then break end
            end
            return syntax.node("ExportTypeStat", children)
        elseif t == "do" then
            depth = depth + 1
            if checkDepth() then
                depth = depth - 1
                return syntax.node("ErrorStat", {wrap(advance())})
            end
            local children = {wrap(advance())}
            local foundEnd = false
            while peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                if text(source, nextTok) == "end" then
                    foundEnd = true
                    break
                end
            end
            depth = depth - 1
            if not foundEnd then
                children[#children + 1] = missing("end")
            end
            return syntax.node("DoStat", children)
        elseif t == "while" then
            local children = {wrap(advance())}
            local foundEnd = false
            while peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                if text(source, nextTok) == "end" then
                    foundEnd = true
                    break
                end
            end
            if not foundEnd then
                children[#children + 1] = missing("end")
            end
            return syntax.node("WhileStat", children)
        elseif t == "if" then
            local children = {wrap(advance())}
            local foundEnd = false
            while peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                if text(source, nextTok) == "end" then
                    foundEnd = true
                    break
                end
            end
            if not foundEnd then
                children[#children + 1] = missing("end")
            end
            return syntax.node("IfStat", children)
        elseif t == "for" then
            local children = {wrap(advance())}
            local foundEnd = false
            while peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                if text(source, nextTok) == "end" then
                    foundEnd = true
                    break
                end
            end
            if not foundEnd then
                children[#children + 1] = missing("end")
            end
            return syntax.node("NumericForStat", children)
        elseif t == "repeat" then
            local children = {wrap(advance())}
            local foundUntil = false
            while peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                if text(source, nextTok) == "until" then
                    foundUntil = true
                    if peek() then
                        children[#children + 1] = parseExpr(0)
                    end
                    break
                end
            end
            if not foundUntil then
                children[#children + 1] = missing("until")
            end
            return syntax.node("RepeatStat", children)
        elseif t == "function" then
            local children = {wrap(advance())}
            local foundEnd = false
            while peek() do
                local nextTok = advance()
                children[#children + 1] = wrap(nextTok)
                if text(source, nextTok) == "end" then
                    foundEnd = true
                    break
                end
            end
            if not foundEnd then
                children[#children + 1] = missing("end")
            end
            return syntax.node("FunctionStat", children)
        else
            -- Try to parse as an assignment or call statement
            local startI = i
            local expr = parseExpr(0)
            local nextTok = peek()
            if nextTok and (text(source, nextTok) == "=" or text(source, nextTok) == "," or
                            text(source, nextTok) == "+=" or text(source, nextTok) == "-=" or
                            text(source, nextTok) == "*=" or text(source, nextTok) == "/=" or
                            text(source, nextTok) == "//=" or text(source, nextTok) == "%=" or
                            text(source, nextTok) == "^=" or text(source, nextTok) == "..=") then
                local children = {expr}
                while peek() do
                    local opText = text(source, peek())
                    if opText == "=" or opText == "," or opText == "+=" or opText == "-=" or
                       opText == "*=" or opText == "/=" or opText == "//=" or opText == "%=" or
                       opText == "^=" or opText == "..=" then
                        if dialect == "lua51" and opText ~= "=" and opText ~= "," then
                            checkDialect(peek(), "compound_assignment")
                        end
                        children[#children + 1] = wrap(advance())
                        if peek() then
                            children[#children + 1] = parseExpr(0)
                        end
                    else
                        break
                    end
                end
                return syntax.node("AssignStat", children)
            elseif expr and (expr.kind == "CallExpr" or expr.kind == "MethodCallExpr") then
                return syntax.node("CallStat", {expr})
            else
                -- Unexpected token where a statement is expected
                i = startI
                local children = {}
                while peek() do
                    local nextTok2 = peek()
                    local nt = text(source, nextTok2)
                    if nt == "end" or nt == "else" or nt == "elseif" or nt == "until" or
                       nt == "local" or nt == "function" or nt == "if" or nt == "while" or nt == "for" or
                       nt == "do" or nt == "repeat" or nt == "return" or nt == "break" or nt == "continue" then
                        break
                    end
                    children[#children + 1] = wrap(advance())
                end
                if #children > 0 then
                    -- Only emit unexpected_token when we are inside a block that already has statements
                    -- (avoids false positives on pure expression files)
                    return nil
                end
                return nil
            end
        end
    end

    -- Try to parse as a sequence of statements; fall back to flat for anything we don't handle yet.
    local statements = {}
    local handled = true
    while peek() and handled do
        local stmt = parseStatement()
        if stmt then
            statements[#statements + 1] = stmt
        else
            handled = false
        end
    end

    if handled then
        statements[#statements + 1] = wrap(raw[#raw])
        return syntax.node("Chunk", statements), diagnostics
    end

    i = 1
    diagnostics = {}
    local children = {}
    if text(source, raw[1]) == "return" then
        children[#children + 1] = wrap(advance())
    end
    if peek() then children[#children + 1] = parseExpr(0) end
    while peek() do children[#children + 1] = wrap(advance()) end
    children[#children + 1] = wrap(raw[#raw])
    return syntax.node("Chunk", children), diagnostics
end

return parse

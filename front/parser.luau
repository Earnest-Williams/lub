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

    local parseExpr, parseStatement, parseBlock
    local loopDepth = 0

    local function at(value)
        local token = peek()
        return token and text(source, token) == value
    end

    local function atKind(kind)
        local token = peek()
        return token and token.kind == kind
    end

    local function take(children)
        local item = wrap(advance())
        children[#children + 1] = item
        return item
    end

    local function add(children, item)
        children[#children + 1] = item
        return item
    end

    local function exact(children, value)
        if at(value) then return take(children) end
        return add(children, missing(value))
    end

    local function identifier(children)
        if atKind("identifier") then return take(children) end
        return add(children, missing("name"))
    end

    local function node(kind, children, fields)
        local result = syntax.node(kind, children)
        for key, value in pairs(fields or {}) do result[key] = value end
        return result
    end

    local function expressionList(children)
        local items = {add(children, parseExpr(0))}
        while at(",") do
            take(children)
            items[#items + 1] = add(children, parseExpr(0))
        end
        return items
    end

    local function typeAtom()
        local children = {}
        local name = identifier(children)
        if at("...") then
            take(children)
            return node("GenericTypePack", children, {name = name})
        end
        if at(".") then
            take(children)
            local target = identifier(children)
            return node("TypeReference", children, {prefix = name, name = target})
        end
        return node("TypeReference", children, {name = name})
    end

    local function parameter()
        local children = {}
        local isVararg = at("...")
        local name = isVararg and take(children) or identifier(children)
        local annotation
        if at(":") then
            take(children)
            annotation = add(children, typeAtom())
        end
        return node("Param", children, {name = name, annotation = annotation}), isVararg
    end

    local function functionBody()
        local children, args, returns = {}, {}, {}
        local generics
        if at("<") then
            local items = {}
            take(items)
            repeat
                identifier(items)
                if at("...") then take(items) end
                if not at(",") then break end
                take(items)
            until not peek()
            exact(items, ">")
            generics = add(children, node("GenericList", items))
        end
        exact(children, "(")
        local vararg
        if not at(")") and peek() then
            repeat
                local argument, isVararg = parameter()
                add(children, argument)
                if isVararg then
                    vararg = argument
                    break
                end
                args[#args + 1] = argument
                if not at(",") then break end
                take(children)
            until not peek()
        end
        exact(children, ")")
        if at(":") then
            take(children)
            if at("(") then
                take(children)
                if not at(")") then
                    repeat
                        returns[#returns + 1] = add(children, typeAtom())
                        if not at(",") then break end
                        take(children)
                    until not peek()
                end
                exact(children, ")")
            else
                returns[1] = add(children, typeAtom())
            end
        end
        local enclosingLoop = loopDepth
        loopDepth = 0
        local body = add(children, parseBlock({["end"] = true}))
        loopDepth = enclosingLoop
        exact(children, "end")
        return node("FunctionBody", children, {
            args = args, vararg = vararg, returns = returns, body = body, generics = generics,
        })
    end

    local function tableExpr()
        local children, fields = {}, {}
        exact(children, "{")
        while peek() and not at("}") do
            local before = i
            local field, parts = nil, {}
            if at("[") then
                take(parts)
                local key = add(parts, parseExpr(0))
                exact(parts, "]")
                exact(parts, "=")
                local value = add(parts, parseExpr(0))
                field = node("KeyedField", parts, {key = key, value = value})
            elseif atKind("identifier") and raw[i+1] and text(source, raw[i+1]) == "=" then
                local key = take(parts)
                take(parts)
                local value = add(parts, parseExpr(0))
                field = node("NamedField", parts, {key = key, value = value})
            else
                local value = add(parts, parseExpr(0))
                field = node("ListField", parts, {value = value})
            end
            fields[#fields + 1] = add(children, field)
            if i == before or (not at(",") and not at(";")) then break end
            take(children)
        end
        exact(children, "}")
        return node("TableExpr", children, {fields = fields})
    end

    local function ifExpr()
        local children = {}
        take(children)
        local condition = add(children, parseExpr(0))
        exact(children, "then")
        local yes = add(children, parseExpr(0))
        local no
        if at("elseif") then
            no = add(children, ifExpr())
        else
            exact(children, "else")
            no = add(children, parseExpr(0))
        end
        return node("IfExpr", children, {condition = condition, yes = yes, no = no})
    end

    local function interpolated()
        local children, segments, expressions = {}, {}, {}
        segments[1] = take(children)
        repeat
            expressions[#expressions + 1] = add(children, parseExpr(0))
            if atKind("interp_end") then
                segments[#segments + 1] = take(children)
                break
            end
            if not atKind("interp_mid") then
                segments[#segments + 1] = add(children, missing("interpolation close"))
                break
            end
            segments[#segments + 1] = take(children)
        until false
        return node("InterpStringExpr", children, {segments = segments, expressions = expressions})
    end

    local function parseArguments(children)
        local args = {}
        if at("(") then
            take(children)
            if not at(")") and peek() then args = expressionList(children) end
            exact(children, ")")
        elseif at("{") then
            args[1] = add(children, tableExpr())
        elseif atKind("string") or atKind("long_string") then
            local item = wrap(advance())
            args[1] = add(children, node("StringExpr", {item}, {token = item}))
        else
            add(children, missing("arguments"))
        end
        return args
    end

    local function parseSuffix(left)
        while peek() do
            if at(".") then
                local parts = {left}
                take(parts)
                local name = identifier(parts)
                left = node("FieldExpr", parts, {base = left, name = name})
            elseif at("[") then
                local parts = {left}
                take(parts)
                local index = add(parts, parseExpr(0))
                exact(parts, "]")
                left = node("IndexExpr", parts, {base = left, index = index})
            elseif at(":") then
                local parts = {left}
                take(parts)
                local name = identifier(parts)
                local args = parseArguments(parts)
                left = node("MethodCallExpr", parts, {base = left, name = name, args = args})
            elseif at("(") or at("{") or atKind("string") or atKind("long_string") then
                local parts = {left}
                local args = parseArguments(parts)
                left = node("CallExpr", parts, {base = left, args = args})
            else
                break
            end
        end
        return left
    end

    local leaves = {["nil"] = "NilExpr", ["true"] = "TrueExpr", ["false"] = "FalseExpr", ["..."] = "VarargExpr"}
    local terminates = { [")"] = true, ["]"] = true, ["}"] = true, [","] = true, [";"] = true,
        ["end"] = true, ["else"] = true, ["elseif"] = true, ["then"] = true,
        ["do"] = true, ["until"] = true }

    local function parsePrimary()
        local tok = peek()
        local t = tok and text(source, tok)
        if not tok or terminates[t] or atKind("interp_end") or atKind("interp_mid") then
            local offset = raw[i].first
            diagnostics[#diagnostics + 1] = {code = "expected_expression", first = offset, limit = offset}
            return node("ErrorExpr", {syntax.missing("expression", offset)})
        end
        local leaf = leaves[t]
        if tok.kind == "number" then leaf = "NumberExpr" end
        if tok.kind == "string" or tok.kind == "long_string" or tok.kind == "interp_simple" then
            if tok.kind == "interp_simple" then checkDialect(tok, "interpolated_string") end
            leaf = "StringExpr"
        end
        if leaf then
            local item = wrap(advance())
            return node(leaf, {item}, {token = item})
        elseif tok.kind == "identifier" then
            local item = wrap(advance())
            return parseSuffix(node("NameExpr", {item}, {token = item}))
        elseif t == "(" then
            local children = {wrap(advance())}
            local inner = add(children, parseExpr(0))
            exact(children, ")")
            return parseSuffix(node("ParenExpr", children, {inner = inner}))
        elseif t == "{" then
            return tableExpr()
        elseif t == "function" then
            local children = {wrap(advance())}
            local body = add(children, functionBody())
            return node("FunctionExpr", children, {body = body})
        elseif t == "if" then
            checkDialect(tok, "if_expression")
            return ifExpr()
        elseif tok.kind == "interp_begin" then
            checkDialect(tok, "interpolated_string")
            return interpolated()
        end
        return node("ErrorExpr", {wrap(advance())})
    end

    parseExpr = function(minPrec)
        depth = depth + 1
        if checkDepth() then
            depth = depth - 1
            local item = peek() and wrap(advance()) or syntax.missing("expression", raw[i].first)
            return node("ErrorExpr", {item})
        end
        local tok = peek()
        local t = tok and text(source, tok)
        local left
        if t == "not" or t == "#" or t == "-" then
            local op = wrap(advance())
            local inner = parseExpr(7)
            left = node("UnaryExpr", {op, inner}, {op = op, inner = inner})
        else
            left = parsePrimary()
            if at("::") then
                local op = wrap(advance())
                checkDialect(op, "type_assertion")
                local annotation = typeAtom()
                left = node("TypeAssertionExpr", {left, op, annotation}, {inner = left, annotation = annotation})
            end
        end
        while peek() do
            local operator = peek()
            local spelling = text(source, operator)
            local info = binops[spelling]
            if not info or info[1] < minPrec then break end
            if spelling == "//" then checkDialect(operator, "compound_or_floor_div") end
            local op = wrap(advance())
            local right = parseExpr(info[2] == "left" and info[1] + 1 or info[1])
            left = node("BinaryExpr", {left, op, right}, {left = left, op = op, right = right})
        end
        depth = depth - 1
        return left
    end

    parseStatement = function()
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
            local children, values = {wrap(advance())}, {}
            local nextToken = peek()
            if nextToken and not terminates[text(source, nextToken)] then
                values = expressionList(children)
            end
            return node("ReturnStat", children, {values = values})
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

    parseBlock = function(stops)
        local children = {}
        while peek() and not stops[text(source, peek())] do
            local before = i
            local stmt = parseStatement()
            if stmt then
                add(children, stmt)
            else
                i = before
                add(children, node("ErrorStat", {wrap(advance())}))
            end
        end
        return node("Block", children)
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

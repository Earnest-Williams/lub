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
                if at("(") and source:position(name.limit) ~= source:position(peek().first) then
                    diagnostics[#diagnostics + 1] = {code = "ambiguous_call", first = peek().first, limit = peek().limit}
                end
                local args = parseArguments(parts)
                left = node("MethodCallExpr", parts, {base = left, name = name, args = args})
            elseif at("(") or at("{") or atKind("string") or atKind("long_string") then
                local parts = {left}
                if at("(") and source:position(left.limit) ~= source:position(peek().first) then
                    diagnostics[#diagnostics + 1] = {code = "ambiguous_call", first = peek().first, limit = peek().limit}
                end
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

    local blockEnd = {["end"] = true, ["else"] = true, ["elseif"] = true, ["until"] = true}
    local compound = {["+="] = true, ["-="] = true, ["*="] = true, ["/="] = true,
        ["//="] = true, ["%="] = true, ["^="] = true, ["..="] = true}

    local function diagnostic(code, item, detail)
        diagnostics[#diagnostics + 1] = {
            code = code, first = item.first, limit = item.limit, detail = detail,
        }
    end

    local function binding()
        local children = {}
        local name = identifier(children)
        local annotation
        if at(":") then
            checkDialect(peek(), "type_annotation")
            take(children)
            annotation = add(children, typeAtom())
        end
        return node("Param", children, {name = name, annotation = annotation})
    end

    local function loopBody(stops)
        loopDepth = loopDepth + 1
        local body = parseBlock(stops)
        loopDepth = loopDepth - 1
        return body
    end

    local function ifStatement()
        local children, clauses = {}, {}
        take(children)
        local condition = add(children, parseExpr(0))
        exact(children, "then")
        local stops = {["elseif"] = true, ["else"] = true, ["end"] = true}
        local yes = add(children, parseBlock(stops))
        while at("elseif") do
            local clause = {}
            take(clause)
            local cond = add(clause, parseExpr(0))
            exact(clause, "then")
            local body = add(clause, parseBlock(stops))
            clauses[#clauses + 1] = add(children, node("ElseIfClause", clause, {condition = cond, body = body}))
        end
        local otherwise
        if at("else") then
            local clause = {}
            take(clause)
            local body = add(clause, parseBlock({["end"] = true}))
            otherwise = add(children, node("ElseClause", clause, {body = body}))
        end
        exact(children, "end")
        return node("IfStat", children, {condition = condition, yes = yes, clauses = clauses, otherwise = otherwise})
    end

    local function functionStatement(children, attributes, isLocal)
        exact(children, "function")
        local parts = {}
        local first = identifier(parts)
        local name
        if isLocal then
            name = add(children, first)
        else
            local target = node("NameExpr", parts, {token = first})
            local method
            while at(".") or at(":") do
                local colon = at(":")
                parts = {target}
                take(parts)
                local field = identifier(parts)
                target = node("FieldExpr", parts, {base = target, name = field})
                if colon then
                    method = field
                    break
                end
            end
            name = add(children, target)
            if method then
                local body = add(children, functionBody())
                return node("FunctionStat", children, {name = name, attributes = attributes, body = body, method = name})
            end
        end
        local body = add(children, functionBody())
        return node(isLocal and "LocalFunctionStat" or "FunctionStat", children,
            {name = name, attributes = attributes, body = body})
    end

    local function attributes()
        local children, items = {}, {}
        while at("@") do
            local parts = {}
            local mark = take(parts)
            checkDialect(mark, "attribute")
            local name = identifier(parts)
            items[#items + 1] = add(children, node("Attribute", parts, {name = name}))
        end
        return children, items
    end

    local function statementPrefix()
        local token = peek()
        if token.kind == "identifier" then
            local name = wrap(advance())
            return parseSuffix(node("NameExpr", {name}, {token = name}))
        end
        local children = {wrap(advance())}
        local inner = add(children, parseExpr(0))
        exact(children, ")")
        return parseSuffix(node("ParenExpr", children, {inner = inner}))
    end

    local function assignmentTarget(item)
        if item.kind ~= "NameExpr" and item.kind ~= "FieldExpr" and item.kind ~= "IndexExpr" then
            diagnostic("invalid_assignment_target", item)
        end
    end

    parseStatement = function()
        local tok = peek()
        local t = text(source, tok)
        if t == "@" then
            local children, items = attributes()
            local isLocal = at("local")
            if isLocal then take(children) end
            if at("function") then return functionStatement(children, items, isLocal) end
            diagnostic("unexpected_token", tok, "attribute without a function")
            return node("ErrorStat", children)
        elseif t == "local" then
            local children = {wrap(advance())}
            if at("function") then return functionStatement(children, {}, true) end
            local names, values = {}, {}
            repeat
                names[#names + 1] = add(children, binding())
                if not at(",") then break end
                take(children)
            until not peek()
            if at("=") then
                take(children)
                values = expressionList(children)
            end
            return node("LocalStat", children, {names = names, values = values})
        elseif t == "function" then
            return functionStatement({}, {}, false)
        elseif t == "return" then
            local children, values = {wrap(advance())}, {}
            if peek() and not terminates[text(source, peek())] then
                values = expressionList(children)
            end
            return node("ReturnStat", children, {values = values})
        elseif t == "break" then
            if loopDepth == 0 then diagnostic("unexpected_token", tok, "break outside a loop") end
            return node("BreakStat", {wrap(advance())})
        elseif t == "if" then
            return ifStatement()
        elseif t == "do" then
            local children = {wrap(advance())}
            local body = add(children, parseBlock({["end"] = true}))
            exact(children, "end")
            return node("DoStat", children, {body = body})
        elseif t == "while" then
            local children = {wrap(advance())}
            local condition = add(children, parseExpr(0))
            exact(children, "do")
            local body = add(children, loopBody({["end"] = true}))
            exact(children, "end")
            return node("WhileStat", children, {condition = condition, body = body})
        elseif t == "repeat" then
            local children = {wrap(advance())}
            local body = add(children, loopBody({["until"] = true}))
            exact(children, "until")
            local condition = add(children, parseExpr(0))
            return node("RepeatStat", children, {condition = condition, body = body})
        elseif t == "for" then
            local children = {wrap(advance())}
            local name = add(children, binding())
            if at("=") then
                take(children)
                local first = add(children, parseExpr(0))
                exact(children, ",")
                local last = add(children, parseExpr(0))
                local step
                if at(",") then
                    take(children)
                    step = add(children, parseExpr(0))
                end
                exact(children, "do")
                local body = add(children, loopBody({["end"] = true}))
                exact(children, "end")
                return node("NumericForStat", children, {name = name, start = first, finish = last, step = step, body = body})
            end
            local names = {name}
            while at(",") do
                take(children)
                names[#names + 1] = add(children, binding())
            end
            exact(children, "in")
            local values = expressionList(children)
            exact(children, "do")
            local body = add(children, loopBody({["end"] = true}))
            exact(children, "end")
            return node("GenericForStat", children, {names = names, values = values, body = body})
        elseif t == ";" then
            diagnostic("unexpected_token", tok, "standalone semicolon")
            return node("EmptyStat", {wrap(advance())})
        elseif tok.kind == "identifier" or t == "(" then
            local start = i
            local target = statementPrefix()
            local operation = peek() and text(source, peek())
            if operation == "=" or operation == "," then
                local children, targets = {target}, {target}
                assignmentTarget(target)
                while at(",") do
                    take(children)
                    local nextToken = peek()
                    if not nextToken or (nextToken.kind ~= "identifier" and not at("(")) then
                        add(children, missing("assignment target"))
                        break
                    end
                    local nextTarget = add(children, statementPrefix())
                    targets[#targets + 1] = nextTarget
                    assignmentTarget(nextTarget)
                end
                exact(children, "=")
                local values = expressionList(children)
                return node("AssignStat", children, {targets = targets, values = values})
            elseif compound[operation] then
                local children = {target}
                assignmentTarget(target)
                checkDialect(peek(), "compound_assignment")
                local op = take(children)
                local value = add(children, parseExpr(0))
                return node("CompoundAssignStat", children, {target = target, op = op, value = value})
            elseif target.kind == "CallExpr" or target.kind == "MethodCallExpr" then
                return node("CallStat", {target}, {call = target})
            elseif i == start + 1 and t == "continue" then
                checkDialect(tok, "continue")
                if loopDepth == 0 then diagnostic("unexpected_token", tok, "continue outside a loop") end
                return node("ContinueStat", {target.token})
            elseif i == start + 1 and ((t == "type" and atKind("identifier")) or (t == "export" and at("type")
                and raw[i+1] and raw[i+1].kind == "identifier")) then
                local children = {target.token}
                if t == "export" then take(children) end
                checkDialect(tok, "type_alias")
                identifier(children)
                exact(children, "=")
                add(children, typeAtom())
                return node("TypeAliasStat", children)
            end
            diagnostic("unexpected_token", tok, "expected assignment or call")
            return node("ErrorStat", {target})
        end
        diagnostic("unexpected_token", tok, "expected statement")
        return node("ErrorStat", {wrap(advance())})
    end

    parseBlock = function(stops)
        local children = {}
        depth = depth + 1
        if checkDepth() then
            local skipped = {}
            while peek() and not blockEnd[text(source, peek())] do take(skipped) end
            if #skipped > 0 then add(children, node("ErrorStat", skipped)) end
            depth = depth - 1
            return node("Block", children)
        end
        local previousLast
        while peek() and not stops[text(source, peek())] and (not next(stops) or not blockEnd[text(source, peek())]) do
            local before, token = i, peek()
            if previousLast then
                local code = previousLast == "ReturnStat" and "return_not_last"
                    or previousLast == "BreakStat" and "break_not_last" or "unexpected_token"
                diagnostic(code, token, "statement after " .. previousLast)
                previousLast = nil
            end
            local stmt = add(children, parseStatement())
            if stmt.kind == "ReturnStat" or stmt.kind == "BreakStat" or stmt.kind == "ContinueStat" then
                previousLast = stmt.kind
            end
            if at(";") and stmt.kind ~= "EmptyStat" then
                add(children, node("EmptyStat", {wrap(advance())}))
            end
            assert(i > before)
        end
        depth = depth - 1
        return node("Block", children)
    end

    local statements = parseBlock({}).children
    statements[#statements + 1] = wrap(raw[#raw])
    return syntax.node("Chunk", statements), diagnostics
end

return parse

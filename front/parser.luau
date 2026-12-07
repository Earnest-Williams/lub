-- Expression parser (step 3).
-- Precedence climbing. The tree is still lossless: every token appears
-- in exactly one place in the children lists.

local tokensMod, syntax, dialectRules, resolve
if _VERSION == "Luau" then
    tokensMod = require("./tokens")
    syntax = require("./syntax")
    dialectRules = require("./dialect")
    resolve = require("./resolve")
else
    tokensMod = dofile("front/tokens.luau")
    syntax = dofile("front/syntax.luau")
    dialectRules = dofile("front/dialect.luau")
    resolve = dofile("front/resolve.luau")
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

local NESTING_LIMIT = 200
local limitAbort = {}
local typeWeights = {
    TypeReference = 1, FunctionType = 1, TableType = 2,
    UnionType = 1, IntersectionType = 1, TypeofType = 1, SingletonType = 1,
    GroupedType = 1, TypePack = 1, VariadicTypePack = 1, GenericTypePack = 1,
}

local function parse(source, options)
    options = options or {}
    local dialect = options.dialect
    if dialect == nil then dialect = "luau" end
    if dialect ~= "luau" and dialect ~= "lua51" and dialect ~= "lub" then
        error("unknown parser dialect: " .. tostring(dialect), 2)
    end
    local raw = tokensMod(source, dialect)
    local i = 1
    local diagnostics = {}
    local depth, peak = 0, 0
    local heights = setmetatable({}, {__mode = "k"})
    local statements, statementStart = {}, 1

    local function account(level)
        if level > peak then peak = level end
        if level > NESTING_LIMIT then error(limitAbort, 0) end
    end

    local function enter()
        depth = depth + 1
        account(depth)
    end

    local function leave()
        depth = depth - 1
    end

    local function checkChain(left, extra)
        account(depth + heights[left] + (extra or 0))
    end

    local function diagnostic(code, item, detail)
        diagnostics[#diagnostics + 1] = {
            code = code, first = item.first, limit = item.limit, detail = detail,
        }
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

    local function reportLexical(token)
        for _, trivia in ipairs(token.leading) do
            if trivia.diagnostic then diagnostic(trivia.diagnostic, trivia) end
        end
        if token.diagnostic then diagnostic(token.diagnostic, token) end
    end

    local function peek()
        local token = raw[i]
        if token.kind ~= "eof" then return token end
        return nil
    end
    local function advance()
        local token = peek()
        if token then
            reportLexical(token)
            dialectRules.literal_diagnostics(token, source, diagnostic, dialect)
            i = i + 1
        end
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
    local loopDepth, varargAllowed = 0, true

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

    local function node(kind, children, fields)
        local height = 0
        for _, child in ipairs(children) do
            local inner = heights[child] or 0
            if inner > height then height = inner end
        end
        local weight = typeWeights[kind]
        if not weight then
            weight = kind == "TableExpr" and 2 or ((kind == "Block" or kind:sub(-4) == "Expr") and 1 or 0)
        end
        height = height + weight
        account(height)
        local result = syntax.node(kind, children)
        heights[result] = height
        for key, value in pairs(fields or {}) do result[key] = value end
        return result
    end

    local blockEnd = {["end"] = true, ["else"] = true, ["elseif"] = true, ["until"] = true}
    local starters = {
        ["local"] = true, ["function"] = true, ["if"] = true, ["while"] = true,
        ["for"] = true, ["repeat"] = true, ["do"] = true, ["return"] = true,
        ["break"] = true, ["("] = true, ["@"] = true, [";"] = true,
    }
    local function statementStarter(token)
        return token.kind == "identifier" or starters[text(source, token)]
    end
    local delimiters = {
        [","] = true, [")"] = true, ["]"] = true, ["}"] = true,
        ["then"] = true, ["do"] = true, ["in"] = true, ["->"] = true,
        ["="] = true, ["::"] = true, [":"] = true, [">"] = true,
        interp_end = true, interp_mid = true,
    }
    local function expect(children, value, recovery, kind)
        local function matches()
            if value == "name" then return atKind("identifier") end
            return at(value)
        end
        local skipped = {}
        local token = peek()
        while token and not matches() do
            local spelling = text(source, token)
            if statementStarter(token) or blockEnd[spelling]
                or (recovery and (recovery[spelling] or recovery[token.kind])) then
                break
            end
            local before = i
            take(skipped)
            assert(i > before)
            token = peek()
        end
        if #skipped > 0 then
            local errorNode = add(children, node(kind or "ErrorExpr", skipped))
            diagnostic("unexpected_token", errorNode)
        end
        if matches() then return take(children) end
        return add(children, missing(value))
    end

    local valueRecovery = setmetatable({number = true, string = true, long_string = true,
        interp_simple = true, interp_begin = true, ["{"] = true, ["..."] = true,
        ["nil"] = true, ["true"] = true, ["false"] = true, ["not"] = true,
        ["#"] = true, ["-"] = true}, {__index = delimiters})
    local function exact(children, value, kind)
        local recovery = (value == "=" or value == "in" or value == ",") and valueRecovery or delimiters
        return expect(children, value, recovery, kind)
    end

    local function identifier(children)
        return expect(children, "name", delimiters)
    end

    local function expressionList(children)
        local items = {add(children, parseExpr(0))}
        while at(",") do
            local before = i
            take(children)
            items[#items + 1] = add(children, parseExpr(0))
            assert(i > before)
        end
        return items
    end

    local parseType, typeAtom, typeSuffix, packOrType, typeReturns

    local function followedBy(value)
        return raw[i+1] and text(source, raw[i+1]) == value
    end

    local function typeError(item, detail)
        diagnostics[#diagnostics + 1] = {
            code = "expected_type", first = item.first, limit = item.limit, detail = detail,
        }
    end

    local function isPack(item)
        return item.kind == "GenericTypePack" or item.kind == "VariadicTypePack" or item.kind == "TypePack"
    end

    local function explicitPrefixPack()
        local children = {}
        if at("...") then
            enter()
            take(children)
            local annotation = add(children, parseType())
            leave()
            return node("VariadicTypePack", children, {annotation = annotation})
        elseif atKind("identifier") and followedBy("...") then
            account(depth + 1)
            local name = take(children)
            take(children)
            return node("GenericTypePack", children, {name = name})
        end
    end

    local function genericList(defaults)
        local children, parameters = {}, {}
        take(children)
        local seenPack, seenDefault
        repeat
            local before = i
            local parts = {}
            local name = identifier(parts)
            local dots = at("...") and take(parts) or nil
            if dots then
                seenPack = true
            elseif seenPack then
                typeError(name, "generic types precede type packs")
            end
            local default
            if defaults and at("=") then
                seenDefault = true
                take(parts)
                default = add(parts, dots and packOrType() or parseType())
                if dots and not isPack(default) then typeError(default, "expected a type pack default") end
            elseif seenDefault then
                typeError(name, "expected a default")
            end
            parameters[#parameters + 1] = add(children, node("GenericParameter", parts, {
                name = name, dots = dots, default = default,
            }))
            if not at(",") then break end
            take(children)
            assert(i > before)
        until false
        exact(children, ">")
        return node("GenericList", children, {parameters = parameters})
    end

    local function tableType()
        enter()
        local children, props, indexer, array = {}, {}
        take(children)
        while peek() and not at("}") do
            local before = i
            local parts = {}
            local access
            if (at("read") or at("write")) and not followedBy(":") then access = take(parts) end
            if at("[") then
                take(parts)
                local stringKey = atKind("string") or atKind("long_string")
                local key = stringKey and take(parts) or add(parts, parseType())
                exact(parts, "]")
                exact(parts, ":")
                local value = add(parts, parseType())
                if stringKey then
                    props[#props + 1] = add(children, node("TypeProperty", parts, {
                        name = key, value = value, access = access,
                    }))
                else
                    local item = add(children, node("TypeIndexer", parts, {key = key, value = value, access = access}))
                    if indexer then typeError(key, "duplicate type indexer") else indexer = item end
                end
            elseif atKind("identifier") and followedBy(":") then
                local name = take(parts)
                take(parts)
                local value = add(parts, parseType())
                props[#props + 1] = add(children, node("TypeProperty", parts, {
                    name = name, value = value, access = access,
                }))
            elseif #props == 0 and not indexer then
                local value = add(parts, parseType())
                array = add(children, node("TypeArray", parts, {value = value, access = access}))
                break
            elseif access then
                add(children, node("ErrorType", parts))
                diagnostic("unexpected_token", access, "stray table type access modifier")
            else
                break
            end
            if not at(",") and not at(";") then break end
            take(children)
            assert(i > before)
        end
        exact(children, "}")
        leave()
        return node("TableType", children, {props = props, indexer = indexer, array = array})
    end

    local function parenthesizedType(allowPack, returnContext, generics)
        local children, items = {}, {}
        if generics then add(children, generics) end
        local opening = exact(children, "(")
        local named
        if not at(")") and peek() then
            repeat
                local before = i
                local pack = explicitPrefixPack()
                if pack then
                    items[#items + 1] = add(children, pack)
                    break
                end
                if atKind("identifier") and followedBy(":") then
                    local parts = {}
                    local name = take(parts)
                    take(parts)
                    local annotation = add(parts, parseType())
                    items[#items + 1] = add(children, node("NamedType", parts, {name = name, annotation = annotation}))
                    named = true
                else
                    items[#items + 1] = add(children, parseType())
                end
                if not at(",") then break end
                take(children)
                assert(i > before)
            until false
        end
        exact(children, ")")
        if at("->") or generics or named then
            exact(children, "->")
            local returns = add(children, typeReturns())
            return node("FunctionType", children, {generics = generics, args = items, returns = returns})
        end
        local suffixFollows = at("?") or at("|") or at("&")
        if #items == 1 and not isPack(items[1]) and (not allowPack or returnContext or suffixFollows) then
            return node("GroupedType", children, {inner = items[1]})
        end
        if not allowPack then typeError(opening, "expected a function type") end
        return node(returnContext and "ReturnTypeList" or "TypePack", children, {items = items})
    end

    typeAtom = function(allowPack, returnContext)
        enter()
        local children, result = {}, nil
        if at("{") then
            result = tableType()
        elseif at("(") or at("<") then
            local generics = at("<") and genericList(false) or nil
            result = parenthesizedType(allowPack, returnContext, generics)
        elseif atKind("string") or atKind("long_string") or at("true") or at("false") then
            local literal = take(children)
            result = node("SingletonType", children, {literal = literal})
        elseif atKind("identifier") or at("nil") then
            local name = take(children)
            local prefix, arguments
            local nilType = text(source, name) == "nil"
            if not nilType and at(".") then
                take(children)
                prefix, name = name, identifier(children)
            elseif text(source, name) == "typeof" then
                exact(children, "(")
                local value = add(children, parseExpr(0))
                exact(children, ")")
                result = node("TypeofType", children, {value = value})
            end
            if not result then
                if not nilType and at("<") then
                    arguments = {}
                    take(children)
                    if not at(">") then
                        repeat
                            local before = i
                            arguments[#arguments + 1] = add(children, packOrType())
                            if not at(",") then break end
                            take(children)
                            assert(i > before)
                        until false
                    end
                    exact(children, ">")
                end
                result = node("TypeReference", children, {prefix = prefix, name = name, arguments = arguments})
            end
        else
            local atOffset = raw[i].first
            local item = syntax.missing("type", atOffset)
            typeError(item, "expected a type")
            result = node("ErrorType", {item})
        end
        leave()
        return result
    end

    typeSuffix = function(first)
        local children, items = {}, {}
        local mode, optional
        if first then items[1] = add(children, first) end
        while at("?") or at("|") or at("&") do
            local before = i
            if not mode then
                enter()
                if first then checkChain(first) end
            end
            local op = text(source, peek())
            local token = take(children)
            local nextMode = op == "&" and "IntersectionType" or "UnionType"
            if mode and mode ~= nextMode then typeError(token, "parenthesize mixed union and intersection types") end
            mode = mode or nextMode
            if op ~= "?" then
                items[#items + 1] = add(children, typeAtom(false))
            elseif not optional then
                optional = token
                items[#items + 1] = token
            end
            assert(i > before)
        end
        if not mode then return first end
        leave()
        return node(mode, children, {items = items})
    end

    parseType = function()
        local first
        if not at("|") and not at("&") then first = typeAtom(false) end
        return typeSuffix(first)
    end

    packOrType = function()
        local pack = explicitPrefixPack()
        if pack then return pack end
        local first
        if not at("|") and not at("&") then first = typeAtom(true) end
        if first and isPack(first) then return first end
        return typeSuffix(first)
    end

    typeReturns = function()
        local pack = explicitPrefixPack()
        if pack then return node("ReturnTypeList", {pack}, {items = {pack}}) end
        local first
        if not at("|") and not at("&") then first = typeAtom(true, true) end
        if first and first.kind == "ReturnTypeList" then return first end
        local item = typeSuffix(first)
        return node("ReturnTypeList", {item}, {items = {item}})
    end

    local function parameter()
        local children = {}
        local isVararg = at("...")
        local name = isVararg and take(children) or identifier(children)
        local annotation
        if at(":") then
            checkDialect(peek(), "type_annotation")
            take(children)
            if isVararg then
                local pack
                if atKind("identifier") and followedBy("...") then pack = explicitPrefixPack() end
                if not pack then
                    enter()
                    local element = parseType()
                    leave()
                    pack = node("VariadicTypePack", {element}, {annotation = element})
                end
                annotation = add(children, pack)
            else
                annotation = add(children, parseType())
            end
        end
        return node("Param", children, {name = name, annotation = annotation}), isVararg
    end

    local function functionBody()
        local children, args = {}, {}
        local generics
        if at("<") then
            checkDialect(peek(), "generic_list")
            generics = add(children, genericList(false))
        end
        exact(children, "(")
        local vararg
        if not at(")") and peek() then
            repeat
                local before = i
                local argument, isVararg = parameter()
                add(children, argument)
                if isVararg then
                    vararg = argument
                    break
                end
                args[#args + 1] = argument
                if not at(",") then break end
                take(children)
                assert(i > before)
            until false
        end
        exact(children, ")")
        local returns
        if at(":") then
            checkDialect(peek(), "type_annotation")
            take(children)
            returns = add(children, typeReturns())
        end
        local enclosingLoop, enclosingVararg = loopDepth, varargAllowed
        loopDepth, varargAllowed = 0, vararg ~= nil
        local body = add(children, parseBlock({["end"] = true}))
        loopDepth, varargAllowed = enclosingLoop, enclosingVararg
        exact(children, "end")
        return node("FunctionBody", children, {
            args = args, vararg = vararg, returns = returns, body = body, generics = generics,
        })
    end

    local function tableExpr()
        enter()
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
            if not at(",") and not at(";") then break end
            take(children)
            assert(i > before)
        end
        exact(children, "}")
        leave()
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
            enter()
            no = add(children, ifExpr())
            leave()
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
            local before = i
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
            assert(i > before)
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
        local lineJoin
        while peek() do
            local before, suffix = i, peek()
            local priorLine = source:position(left.limit)
            if at(".") then
                checkChain(left)
                local parts = {left}
                take(parts)
                local name = identifier(parts)
                left = node("FieldExpr", parts, {base = left, name = name})
            elseif at("[") then
                checkChain(left)
                local parts = {left}
                take(parts)
                local index = add(parts, parseExpr(0))
                exact(parts, "]")
                left = node("IndexExpr", parts, {base = left, index = index})
            elseif at(":") then
                checkChain(left)
                local parts = {left}
                take(parts)
                local name = identifier(parts)
                if at("(") and source:position(name.limit) ~= source:position(peek().first) then
                    diagnostics[#diagnostics + 1] = {code = "ambiguous_call", first = peek().first, limit = peek().limit}
                end
                local args = parseArguments(parts)
                left = node("MethodCallExpr", parts, {base = left, name = name, args = args})
            elseif at("(") or at("{") or atKind("string") or atKind("long_string") then
                checkChain(left)
                local parts = {left}
                if at("(") and source:position(left.limit) ~= source:position(peek().first) then
                    diagnostics[#diagnostics + 1] = {code = "ambiguous_call", first = peek().first, limit = peek().limit}
                end
                local args = parseArguments(parts)
                left = node("CallExpr", parts, {base = left, args = args})
            else
                break
            end
            if not lineJoin and source:position(suffix.first) > priorLine then lineJoin = suffix end
            assert(i > before)
        end
        return left, lineJoin
    end

    local leaves = {["nil"] = "NilExpr", ["true"] = "TrueExpr", ["false"] = "FalseExpr", ["..."] = "VarargExpr"}
    local terminates = { [")"] = true, ["]"] = true, ["}"] = true, [","] = true, [";"] = true,
        ["end"] = true, ["else"] = true, ["elseif"] = true, ["then"] = true,
        ["do"] = true, ["until"] = true }

    local attributeNames = {native = true, checked = true}
    local function attributes()
        local children, items, seen = {}, {}, {}
        while at("@") do
            local before = i
            local parts = {}
            local mark = take(parts)
            checkDialect(mark, "attribute")
            local name
            if atKind("identifier") and peek().first == mark.limit then
                name = take(parts)
            else
                name = add(parts, missing("name"))
            end
            local attribute = add(children, node("Attribute", parts, {name = name}))
            items[#items + 1] = attribute
            if dialect ~= "lua51" and not name.missing then
                local spelling = text(source, name)
                if not attributeNames[spelling] then
                    diagnostic("unknown_attribute", attribute, spelling)
                elseif seen[spelling] then
                    diagnostic("duplicate_attribute", attribute, spelling)
                end
                seen[spelling] = true
            end
            assert(i > before)
        end
        return children, items
    end

    local function parsePrimary()
        local tok = peek()
        local t = tok and text(source, tok)
        local leaf = leaves[t]
        if tok and tok.kind == "number" then leaf = "NumberExpr" end
        if tok and (tok.kind == "string" or tok.kind == "long_string" or tok.kind == "interp_simple") then
            if tok.kind == "interp_simple" then checkDialect(tok, "interpolated_string") end
            leaf = "StringExpr"
        end
        if leaf then
            if leaf == "VarargExpr" and not varargAllowed then
                diagnostic("unexpected_token", tok, "vararg outside a variadic function")
            end
            local item = wrap(advance())
            return node(leaf, {item}, {token = item})
        elseif tok and tok.kind == "identifier" then
            local item = wrap(advance())
            return parseSuffix(node("NameExpr", {item}, {token = item}))
        elseif t == "(" then
            local children = {wrap(advance())}
            local inner = add(children, parseExpr(0))
            exact(children, ")")
            return parseSuffix(node("ParenExpr", children, {inner = inner}))
        elseif t == "{" then
            return tableExpr()
        elseif t == "function" or t == "@" then
            local children, items = {}, {}
            if t == "@" then children, items = attributes() end
            if not at("function") then
                add(children, missing("function"))
                return node("ErrorExpr", children)
            end
            take(children)
            local body = add(children, functionBody())
            return node("FunctionExpr", children, {body = body, attributes = items})
        elseif t == "if" then
            checkDialect(tok, "if_expression")
            return ifExpr()
        elseif tok and tok.kind == "interp_begin" then
            checkDialect(tok, "interpolated_string")
            return interpolated()
        end
        local offset = raw[i].first
        local item = syntax.missing("expression", offset)
        diagnostic("expected_expression", item)
        return node("ErrorExpr", {item})
    end

    local function binaryTail(left, minPrec)
        while peek() do
            local before = i
            local operator = peek()
            local spelling = text(source, operator)
            local info = binops[spelling]
            if not info or info[1] < minPrec then break end
            checkChain(left)
            if spelling == "//" then checkDialect(operator, "compound_or_floor_div") end
            local op = wrap(advance())
            local right = parseExpr(info[2] == "left" and info[1] + 1 or info[1])
            left = node("BinaryExpr", {left, op, right}, {left = left, op = op, right = right})
            assert(i > before)
        end
        return left
    end

    parseExpr = function(minPrec)
        enter()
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
                checkChain(left)
                local op = wrap(advance())
                checkDialect(op, "type_assertion")
                local annotation = parseType()
                left = node("TypeAssertionExpr", {left, op, annotation}, {inner = left, annotation = annotation})
            end
        end
        left = binaryTail(left, minPrec)
        leave()
        return left
    end

    local compound = {["+="] = true, ["-="] = true, ["*="] = true, ["/="] = true,
        ["//="] = true, ["%="] = true, ["^="] = true, ["..="] = true}

    local function binding()
        local children = {}
        local name = identifier(children)
        local annotation
        if at(":") then
            checkDialect(peek(), "type_annotation")
            take(children)
            annotation = add(children, parseType())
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
        exact(children, "then", "ErrorStat")
        local stops = {["elseif"] = true, ["else"] = true, ["end"] = true}
        local yes = add(children, parseBlock(stops))
        while at("elseif") do
            local before = i
            local clause = {}
            take(clause)
            local cond = add(clause, parseExpr(0))
            exact(clause, "then", "ErrorStat")
            local body = add(clause, parseBlock(stops))
            clauses[#clauses + 1] = add(children, node("ElseIfClause", clause, {condition = cond, body = body}))
            assert(i > before)
        end
        local otherwise
        if at("else") then
            local clause = {}
            take(clause)
            local body = add(clause, parseBlock({["end"] = true}))
            otherwise = add(children, node("ElseClause", clause, {body = body}))
        end
        exact(children, "end", "ErrorStat")
        return node("IfStat", children, {condition = condition, yes = yes, clauses = clauses, otherwise = otherwise})
    end

    local function functionStatement(children, attributes, isLocal)
        exact(children, "function", "ErrorStat")
        local parts = {}
        local first = identifier(parts)
        local name
        if isLocal then
            for _, item in ipairs(parts) do add(children, item) end
            name = first
        else
            local target = node("NameExpr", parts, {token = first})
            local method
            while at(".") or at(":") do
                checkChain(target, 1)
                local before = i
                local colon = at(":")
                parts = {target}
                take(parts)
                local field = identifier(parts)
                target = node("FieldExpr", parts, {base = target, name = field})
                if colon then
                    method = field
                    break
                end
                assert(i > before)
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

    local function statementPrefix()
        enter()
        local token = peek()
        local target
        if token.kind == "identifier" then
            local name = wrap(advance())
            target = node("NameExpr", {name}, {token = name})
        else
            local children = {wrap(advance())}
            local inner = add(children, parseExpr(0))
            exact(children, ")")
            target = node("ParenExpr", children, {inner = inner})
        end
        local left, lineJoin = parseSuffix(target)
        leave()
        return left, lineJoin
    end

    local function continuationAnchor(item, join)
        if join and source:position(join.first) > source:position(item.limit) then
            return join
        end
        return nil
    end

    local function assignmentTarget(item, join)
        if item.kind ~= "NameExpr" and item.kind ~= "FieldExpr" and item.kind ~= "IndexExpr" then
            diagnostic("invalid_assignment_target", continuationAnchor(item, join) or item)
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
                local before = i
                names[#names + 1] = add(children, binding())
                if not at(",") then break end
                take(children)
                assert(i > before)
            until false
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
            exact(children, "end", "ErrorStat")
            return node("DoStat", children, {body = body})
        elseif t == "while" then
            local children = {wrap(advance())}
            local condition = add(children, parseExpr(0))
            exact(children, "do", "ErrorStat")
            local body = add(children, loopBody({["end"] = true}))
            exact(children, "end", "ErrorStat")
            return node("WhileStat", children, {condition = condition, body = body})
        elseif t == "repeat" then
            local children = {wrap(advance())}
            local body = add(children, loopBody({["until"] = true}))
            exact(children, "until", "ErrorStat")
            local condition = add(children, parseExpr(0))
            return node("RepeatStat", children, {condition = condition, body = body})
        elseif t == "for" then
            local children = {wrap(advance())}
            local name = add(children, binding())
            if at("=") then
                take(children)
                local first = add(children, parseExpr(0))
                exact(children, ",", "ErrorStat")
                local last = add(children, parseExpr(0))
                local step
                if at(",") then
                    take(children)
                    step = add(children, parseExpr(0))
                end
                exact(children, "do", "ErrorStat")
                local body = add(children, loopBody({["end"] = true}))
                exact(children, "end", "ErrorStat")
                return node("NumericForStat", children, {name = name, start = first, finish = last, step = step, body = body})
            end
            local names = {name}
            while at(",") do
                local before = i
                take(children)
                names[#names + 1] = add(children, binding())
                assert(i > before)
            end
            exact(children, "in", "ErrorStat")
            local values = expressionList(children)
            exact(children, "do", "ErrorStat")
            local body = add(children, loopBody({["end"] = true}))
            exact(children, "end", "ErrorStat")
            return node("GenericForStat", children, {names = names, values = values, body = body})
        elseif t == ";" then
            diagnostic("unexpected_token", tok, "standalone semicolon")
            return node("EmptyStat", {wrap(advance())})
        elseif tok.kind == "identifier" or t == "(" then
            local start = i
            local target, lineJoin = statementPrefix()
            local join = peek()
            local operation = join and text(source, join)
            if operation == "=" or operation == "," then
                local children, targets = {target}, {target}
                assignmentTarget(target, join)
                while at(",") do
                    local before = i
                    take(children)
                    local nextToken = peek()
                    if not nextToken or (nextToken.kind ~= "identifier" and not at("(")) then
                        add(children, missing("assignment target"))
                        break
                    end
                    local nextTarget = add(children, statementPrefix())
                    targets[#targets + 1] = nextTarget
                    assignmentTarget(nextTarget, peek())
                    assert(i > before)
                end
                exact(children, "=", "ErrorStat")
                local values = expressionList(children)
                return node("AssignStat", children, {targets = targets, values = values})
            elseif compound[operation] then
                local children = {target}
                assignmentTarget(target, join)
                checkDialect(peek(), "compound_assignment")
                local op = take(children)
                local value = add(children, parseExpr(0))
                return node("CompoundAssignStat", children, {target = target, op = op, value = value})
            elseif binops[operation] or operation == "::" then
                local anchor = continuationAnchor(target, join)
                enter()
                if operation == "::" then
                    local op = wrap(advance())
                    checkDialect(op, "type_assertion")
                    local annotation = parseType()
                    target = node("TypeAssertionExpr", {target, op, annotation}, {inner = target, annotation = annotation})
                end
                local expr = binaryTail(target, 0)
                leave()
                diagnostic("unexpected_token", anchor or expr, "expected assignment or call")
                return node("ErrorStat", {expr})
            elseif target.kind == "CallExpr" or target.kind == "MethodCallExpr" then
                return node("CallStat", {target}, {call = target})
            elseif i == start + 1 and t == "continue" then
                checkDialect(tok, "continue")
                if loopDepth == 0 then diagnostic("unexpected_token", tok, "continue outside a loop") end
                return node("ContinueStat", {target.token})
            elseif i == start + 1 and ((t == "type" and (atKind("identifier") or at("function")))
                or (t == "export" and at("type") and raw[i+1]
                    and (raw[i+1].kind == "identifier" or followedBy("function")))) then
                local children = {target.token}
                local exported = t == "export" and children[1] or nil
                local typeKeyword = exported and take(children) or target.token
                if at("function") then
                    checkDialect(typeKeyword, "type_function")
                    take(children)
                    local name = identifier(children)
                    local body = add(children, functionBody())
                    return node("TypeFunctionStat", children, {exported = exported, name = name, body = body})
                end
                checkDialect(typeKeyword, "type_alias")
                local name = identifier(children)
                local generics = at("<") and add(children, genericList(true)) or nil
                exact(children, "=", "ErrorStat")
                local value = add(children, parseType())
                return node("TypeAliasStat", children, {
                    exported = exported, name = name, generics = generics, value = value,
                })
            end
            diagnostic("unexpected_token", lineJoin or tok, "expected assignment or call")
            return node("ErrorStat", {target})
        end
        diagnostic("unexpected_token", tok, "expected statement")
        return node("ErrorStat", {wrap(advance())})
    end

    local function skipStatement()
        local skipped = {}
        repeat
            local before = i
            take(skipped)
            assert(i > before)
        until not peek() or statementStarter(peek()) or blockEnd[text(source, peek())]
        local item = node("ErrorStat", skipped)
        diagnostic("unexpected_token", item, "expected statement")
        return item
    end

    parseBlock = function(stops)
        local root = not next(stops)
        local children = root and statements or {}
        if not root then enter() end
        local previousLast
        while peek() and (root or not blockEnd[text(source, peek())]) do
            local before, token = i, peek()
            if previousLast and statementStarter(token) then
                local code = previousLast == "ReturnStat" and "return_not_last"
                    or previousLast == "BreakStat" and "break_not_last" or "unexpected_token"
                diagnostic(code, token, "statement after " .. previousLast)
                previousLast = nil
            end
            local stmt = add(children, statementStarter(token) and parseStatement() or skipStatement())
            if stmt.kind == "ReturnStat" or stmt.kind == "BreakStat" or stmt.kind == "ContinueStat" then
                previousLast = stmt.kind
            end
            if at(";") and stmt.kind ~= "EmptyStat" and stmt.kind ~= "ErrorStat" then
                add(children, node("EmptyStat", {wrap(advance())}))
            end
            assert(i > before)
            if root then statementStart = i end
        end
        if not root then
            leave()
            return node("Block", children)
        end
    end

    local ok, failure = pcall(parseBlock, {})
    if not ok then
        if failure ~= limitAbort then error(failure, 0) end
        diagnostic("nesting_too_deep", raw[i])
        local tail = {}
        for index = statementStart, #raw - 1 do tail[#tail + 1] = wrap(raw[index]) end
        statements[#statements + 1] = syntax.node("ErrorStat", tail)
    else
        reportLexical(raw[#raw])
    end
    statements[#statements + 1] = wrap(raw[#raw])
    local tree = syntax.node("Chunk", statements, dialect)
    local resolution
    if options.resolve then
        resolution = resolve(tree, source)
        for _, item in ipairs(resolution.diagnostics) do diagnostics[#diagnostics + 1] = item end
    end
    return tree, diagnostics, peak, resolution
end

return parse

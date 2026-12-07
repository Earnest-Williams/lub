local Source, parse, syntax, lex, dialect
if _VERSION == "Luau" then
    Source = require("./source")
    parse = require("./parser")
    syntax = require("./syntax")
    lex = require("./tokens")
    dialect = require("./dialect")
else
    Source = dofile("front/source.luau")
    parse = dofile("front/parser.luau")
    syntax = dofile("front/syntax.luau")
    lex = dofile("front/tokens.luau")
    dialect = dofile("front/dialect.luau")
end

local function quote(s)
    local out = {'"'}
    for i = 1, #s do
        local code = string.byte(s, i)
        if code == 34 or code == 92 then
            out[#out + 1] = "\\" .. string.char(code)
        elseif code < 32 or code >= 127 then
            out[#out + 1] = string.format("\\u%04x", code)
        else
            out[#out + 1] = string.char(code)
        end
    end
    out[#out + 1] = '"'
    return table.concat(out)
end

local function dump(bytes, locations, mode, path, evidence, resolve)
    local source = Source.new(bytes)
    local tree, diagnostics, peak, resolution = parse(source, {
        dialect = mode or (path and dialect.dialect_for(path, source)), resolve = resolve,
    })
    local errors = syntax.check(tree, source)
    local printed = syntax.print(tree, source)
    local parts = {}
    local reference = locations and lex(source, tree.dialect) or nil
    local nextToken, prior = 1, 0
    local function point(offset)
        local line, column = source:position(offset)
        return tostring(line - 1) .. "," .. tostring(column - 1)
    end
    local function emit(s) parts[#parts + 1] = s end
    local function walk(item)
        local before = prior
        emit('{"kind":')
        emit(quote(item.kind))
        if item.tag == "token" then
            if locations and not item.missing and item.kind ~= "eof" then
                prior = item.limit
                nextToken = nextToken + 1
            end
            emit(',"text":')
            emit(quote(item.missing and "" or source:slice(item.first, item.limit)))
        else
            emit(',"children":[')
            local indices = {}
            for i, child in ipairs(item.children) do
                indices[child] = i
                if i > 1 then emit(",") end
                walk(child)
            end
            emit('],"fields":{')
            local first = true
            for key, value in pairs(item) do
                if not ({tag=true, kind=true, children=true, first=true, limit=true, dialect=true})[key] then
                    if not first then emit(",") end
                    first = false
                    emit(quote(key))
                    emit(":")
                    if indices[value] then
                        emit(tostring(indices[value]))
                    else
                        emit("[")
                        for i, child in ipairs(value) do
                            if i > 1 then emit(",") end
                            emit(tostring(indices[child]))
                        end
                        emit("]")
                    end
                end
            end
            emit("}")
        end
        if evidence and item.first then
            emit(',"offset":' .. tostring(item.first) .. ',"stop":' .. tostring(item.limit))
            if item.missing then
                emit(',"missing":')
                emit(quote(item.text))
            end
        end
        if locations then
            local following = reference[nextToken]
            if item.first then
                emit(',"first":')
                emit(quote(point(item.first)))
                emit(',"limit":')
                emit(quote(point(item.limit)))
            end
            if item.kind == "Block" or item.kind == "Chunk" then
                emit(',"blockFirst":')
                emit(quote(point(before)))
                emit(',"blockLimit":')
                emit(quote(point(following.first)))
            elseif item.kind:match("Stat$") and source:slice(following.first, following.limit) == ";" then
                emit(',"semiLimit":')
                emit(quote(point(following.limit)))
            end
        end
        emit("}")
    end
    emit('{"tree":')
    walk(tree)
    emit(',"diagnostics":[')
    for i, diag in ipairs(diagnostics) do
        if i > 1 then emit(",") end
        emit(quote(diag.code))
    end
    emit('],"diagnosticSpans":[')
    if evidence then
        for i, diag in ipairs(diagnostics) do
            if i > 1 then emit(",") end
            emit('[' .. tostring(diag.first) .. ',' .. tostring(diag.limit) .. ']')
        end
    end
    emit('],"violations":[')
    for i, issue in ipairs(errors) do
        if i > 1 then emit(",") end
        emit(quote(issue))
    end
    emit('],"nesting":' .. tostring(peak) .. ',"lossless":')
    emit(tostring(printed == bytes))
    if resolution then
        emit(',"references":[')
        for i, ref in ipairs(resolution.references) do
            if i > 1 then emit(",") end
            emit("[")
            emit(quote(ref.name)); emit(",")
            emit(quote(ref.namespace)); emit(",")
            emit(quote(ref.kind)); emit(",")
            emit(quote(point(ref.token.first))); emit(",")
            emit(ref.declaration and quote(point(ref.declaration.token.first)) or "null"); emit(",")
            emit(tostring(ref.forbidden == true))
            emit("]")
        end
        emit('],"upvalues":[')
        for i, fn in ipairs(resolution.functions) do
            if i > 1 then emit(",") end
            emit("[")
            for j, capture in ipairs(fn.upvalues) do
                if j > 1 then emit(",") end
                emit(quote(capture.name))
            end
            emit("]")
        end
        emit("]")
    end
    emit("}")
    return table.concat(parts)
end

if _VERSION ~= "Luau" and arg and arg[0] and arg[0]:match("([^/\\]+)$") == "dump.luau" then
    local file = assert(io.open(assert(arg[1], "pass a source file"), "rb"))
    local bytes = file:read("*a")
    file:close()
    print(dump(bytes, arg[2] == "--locations", nil, arg[1]))
end
return dump

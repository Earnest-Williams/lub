local Source, parse, syntax
if _VERSION == "Luau" then
    Source = require("./source")
    parse = require("./parser")
    syntax = require("./syntax")
else
    Source = dofile("front/source.luau")
    parse = dofile("front/parser.luau")
    syntax = dofile("front/syntax.luau")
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

local function dump(bytes)
    local source = Source.new(bytes)
    local tree, diagnostics = parse(source)
    local errors = syntax.check(tree, source)
    local printed = syntax.print(tree, source)
    local parts = {}
    local function emit(s) parts[#parts + 1] = s end
    local function walk(item)
        emit('{"kind":')
        emit(quote(item.kind))
        if item.tag == "token" then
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
                if not ({tag=true, kind=true, children=true, first=true, limit=true})[key] then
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
        emit("}")
    end
    emit('{"tree":')
    walk(tree)
    emit(',"diagnostics":[')
    for i, diag in ipairs(diagnostics) do
        if i > 1 then emit(",") end
        emit(quote(diag.code))
    end
    emit('],"violations":[')
    for i, issue in ipairs(errors) do
        if i > 1 then emit(",") end
        emit(quote(issue))
    end
    emit('],"lossless":')
    emit(tostring(printed == bytes))
    emit("}")
    return table.concat(parts)
end

if _VERSION ~= "Luau" and arg and arg[0] and arg[0]:match("([^/\\]+)$") == "dump.luau" then
    local file = assert(io.open(assert(arg[1], "pass a source file"), "rb"))
    local bytes = file:read("*a")
    file:close()
    print(dump(bytes))
end
return dump

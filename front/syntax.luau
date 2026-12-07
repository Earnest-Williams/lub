-- Syntax tree types, constructors, printer and checker.
-- Invariants from the P1 milestone guide, section 4.3.

local lexTokens
if _VERSION == "Luau" then
    lexTokens = require("./tokens")
else
    lexTokens = dofile("front/tokens.luau")
end

local function token(kind, first, limit, leading, diagnostic)
    return {
        tag = "token",
        kind = kind,
        first = first,
        limit = limit,
        leading = leading or {},
        diagnostic = diagnostic,
        missing = nil,
    }
end

local function missing(text, at)
    return {
        tag = "token",
        kind = "symbol",
        first = at,
        limit = at,
        leading = {},
        diagnostic = nil,
        missing = true,
        text = text,
    }
end

local bounds = setmetatable({}, {__mode = "k"})

local function extend(span, child)
    if child.realFirst ~= nil then
        if span.realFirst == nil then span.realFirst = child.realFirst end
        span.realLimit = child.realLimit
    end
    if span.missingFirst == nil then span.missingFirst = child.missingFirst end
end

local function tokenSpan(item)
    if item.missing then return {missingFirst = item.first} end
    return {realFirst = item.first, realLimit = item.limit}
end

local function range(span)
    if span.realFirst ~= nil then return span.realFirst, span.realLimit end
    return span.missingFirst, span.missingFirst
end

local function node(kind, children, dialect)
    local n = {tag = "node", kind = kind, children = children or {}}
    local span = {}
    for _, child in ipairs(n.children) do
        extend(span, bounds[child] or tokenSpan(child))
    end
    n.first, n.limit = range(span)
    bounds[n] = span
    if dialect then n.dialect = dialect end
    return n
end

local function print(tree, source)
    local parts, pending = {}, {tree}
    while #pending > 0 do
        local item = table.remove(pending)
        if item.tag == "token" then
            if not item.missing then
                for _, trivia in ipairs(item.leading or {}) do
                    parts[#parts + 1] = source:slice(trivia.first, trivia.limit)
                end
                parts[#parts + 1] = source:slice(item.first, item.limit)
            end
        elseif item.tag == "node" then
            for index = #item.children, 1, -1 do
                pending[#pending + 1] = item.children[index]
            end
        end
    end
    return table.concat(parts)
end

local function arraySize(items)
    if type(items) ~= "table" then return nil end
    local count, limit = 0, 0
    for key in pairs(items) do
        if type(key) ~= "number" or key < 1 or key % 1 ~= 0 then return nil end
        count = count + 1
        limit = math.max(limit, key)
    end
    if count == limit then return count end
    return nil
end

local function sameToken(a, b)
    return b and a.kind == b.kind and a.first == b.first and a.limit == b.limit
        and a.diagnostic == b.diagnostic
end

local nodeFields = {tag = true, kind = true, first = true, limit = true, children = true}

local function check(tree, source)
    local dialect = type(tree) == "table" and tree.dialect or nil
    local reference = lexTokens(source, dialect)
    local violations, seen = {}, {}
    local position, eofCount = 1, 0

    local function report(message)
        violations[#violations + 1] = message
    end

    local function validOffset(offset)
        return type(offset) == "number" and offset % 1 == 0
            and offset >= 0 and offset <= #source.bytes
    end

    local function checkLeading(item, expected)
        local leading = item.leading
        local count = arraySize(leading)
        if not count then report("invalid leading trivia list"); return end
        if count ~= #expected then report("leading trivia count mismatch") end
        for index = 1, count do
            local trivia = leading[index]
            if type(trivia) ~= "table" then
                report("invalid trivia item")
            else
                if seen[trivia] then report("tree item appears more than once") end
                seen[trivia] = true
                if not sameToken(trivia, expected[index]) then
                    report("leading trivia does not match the source")
                end
            end
        end
    end

    local function checkToken(item)
        if not validOffset(item.first) or not validOffset(item.limit) or item.first > item.limit then
            report("invalid token span")
        end
        if item.missing then
            if item.missing ~= true or item.kind == "eof" or type(item.text) ~= "string" or item.text == "" then
                report("invalid missing token")
            end
            if item.first ~= item.limit then report("missing token has non-zero width") end
            local previous, following = reference[position - 1], reference[position]
            if validOffset(item.first) and ((previous and item.first < previous.limit)
                or (following and item.first > following.first)) then
                report("missing token is outside its insertion boundary")
            end
            checkLeading(item, {})
        else
            local expected = reference[position]
            if item.kind == "eof" then eofCount = eofCount + 1 end
            if not sameToken(item, expected) then
                report("token does not match the source in order")
            end
            checkLeading(item, expected and expected.leading or {})
            position = position + 1
        end
        return tokenSpan(item)
    end

    local function checkFields(item, children)
        for key, value in pairs(item) do
            if key == "dialect" then
                if item ~= tree or item.kind ~= "Chunk" or (value ~= "luau" and value ~= "lua51" and value ~= "lub") then
                    report("invalid dialect metadata")
                end
            elseif not nodeFields[key] and not children[value] then
                local count = arraySize(value)
                if not count then
                    report("named field does not refer to a direct child or child list")
                else
                    for index = 1, count do
                        if not children[value[index]] then report("named field list refers outside children") end
                    end
                end
            end
        end
    end

    local function visit(item)
        if type(item) ~= "table" then report("invalid tree item"); return {} end
        if seen[item] then report("tree item appears more than once"); return {} end
        seen[item] = true
        if item.tag == "token" then return checkToken(item) end
        if item.tag ~= "node" or type(item.kind) ~= "string" then
            report("invalid node"); return {}
        end
        local count = arraySize(item.children)
        if not count then report("invalid children list"); return {} end
        local span, children = {}, {}
        for index = 1, count do
            local child = item.children[index]
            if type(child) == "table" then children[child] = true end
            extend(span, visit(child))
        end
        checkFields(item, children)
        local first, limit = range(span)
        if item.first ~= first or item.limit ~= limit then report("node span does not match children") end
        return span
    end

    if type(tree) ~= "table" or tree.tag ~= "node" or tree.kind ~= "Chunk" then
        report("root is not a Chunk node")
    else
        local count = arraySize(tree.children)
        local last = count and tree.children[count]
        if type(last) ~= "table" or last.tag ~= "token" or last.kind ~= "eof" or last.missing then
            report("chunk does not end with eof")
        end
    end
    visit(tree)
    if position ~= #reference + 1 then report("real token count does not match the source") end
    if eofCount ~= 1 then report("tree must contain exactly one eof token") end
    return violations
end

local function compact(node)
    if not node then return "?" end
    if node.tag == "token" then
        return node.kind or "?"
    end
    if node.tag ~= "node" then return "?" end
    local parts = {node.kind}
    for _, child in ipairs(node.children or {}) do
        if child.tag == "node" then
            parts[#parts + 1] = compact(child)
        end
    end
    return "(" .. table.concat(parts, " ") .. ")"
end

local function sorted_diagnostics(diagnostics)
    local order, sorted = {}, {}
    for index = 1, #diagnostics do order[index] = index end
    table.sort(order, function(left, right)
        local a, b = diagnostics[left], diagnostics[right]
        if a.first ~= b.first then return a.first < b.first end
        if a.limit ~= b.limit then return a.limit < b.limit end
        return left < right
    end)
    for index, original in ipairs(order) do
        sorted[index] = diagnostics[original]
    end
    return sorted
end

return {
    token = token,
    missing = missing,
    node = node,
    print = print,
    check = check,
    compact = compact,
    sorted_diagnostics = sorted_diagnostics,
}

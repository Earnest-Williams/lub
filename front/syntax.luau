-- Syntax tree types, constructors, printer and checker.
-- Invariants from the P1 milestone guide, section 4.3.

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

local function node(kind, children)
    local n = {
        tag = "node",
        kind = kind,
        children = children or {},
    }
    -- Compute first/limit from children when possible
    local first, limit
    for _, child in ipairs(n.children) do
        if child.first and (not first or child.first < first) then
            first = child.first
        end
        if child.limit and (not limit or child.limit > limit) then
            limit = child.limit
        end
    end
    n.first = first
    n.limit = limit
    return n
end

-- print requires the Source so it can recover exact token and trivia text.
local function print(tree, source)
    local parts = {}
    local function visit(item)
        if item.tag == "token" then
            for _, triv in ipairs(item.leading or {}) do
                parts[#parts + 1] = source:slice(triv.first, triv.limit)
            end
            if not item.missing then
                parts[#parts + 1] = source:slice(item.first, item.limit)
            end
        elseif item.tag == "node" then
            for _, child in ipairs(item.children) do
                visit(child)
            end
        end
    end
    visit(tree)
    return table.concat(parts)
end

local function check(tree, source)
    local violations = {}
    local seen = {}
    local tokenCount = 0

    local function visit(item)
        if item.tag == "token" then
            tokenCount = tokenCount + 1
            if seen[item] then
                violations[#violations + 1] = "token appears more than once"
            end
            seen[item] = true
            if item.missing then
                if item.first ~= item.limit then
                    violations[#violations + 1] = "missing token has non-zero width"
                end
                if item.leading and #item.leading > 0 then
                    violations[#violations + 1] = "missing token has leading trivia"
                end
            end
        elseif item.tag == "node" then
            if not item.children then
                violations[#violations + 1] = "node missing children list"
            else
                for _, child in ipairs(item.children) do
                    visit(child)
                end
            end
        else
            violations[#violations + 1] = "unknown item tag"
        end
    end

    if tree.tag ~= "node" or tree.kind ~= "Chunk" then
        violations[#violations + 1] = "root is not a Chunk node"
    end
    visit(tree)

    local last = tree.children and tree.children[#tree.children]
    if not last or last.kind ~= "eof" then
        violations[#violations + 1] = "chunk does not end with eof"
    end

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

return {
    token = token,
    missing = missing,
    node = node,
    print = print,
    check = check,
    compact = compact,
}

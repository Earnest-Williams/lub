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
    local function visit(item, path)
        if item.tag == "token" then
            if seen[item] then
                violations[#violations + 1] = "token appears more than once"
            end
            seen[item] = true
            if item.missing and item.first ~= item.limit then
                violations[#violations + 1] = "missing token has non-zero width"
            end
        elseif item.tag == "node" then
            for _, child in ipairs(item.children) do
                visit(child, path)
            end
        end
    end
    visit(tree, "root")
    -- The root should end with an eof token
    local last = tree.children and tree.children[#tree.children]
    if not last or last.kind ~= "eof" then
        violations[#violations + 1] = "chunk does not end with eof"
    end
    return violations
end

return {
    token = token,
    missing = missing,
    node = node,
    print = print,
    check = check,
}

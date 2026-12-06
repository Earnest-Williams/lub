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
    -- Full invariant checks will be filled in subsequent commits.
    return violations
end

return {
    token = token,
    missing = missing,
    node = node,
    print = print,
    check = check,
}

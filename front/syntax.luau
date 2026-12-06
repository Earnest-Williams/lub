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

local function print(tree)
    local parts = {}
    local function visit(item)
        if item.tag == "token" then
            for _, triv in ipairs(item.leading or {}) do
                -- trivia text is recovered from the source via the caller;
                -- the printer is used after the tree is built against a Source.
                -- For unit tests we store text on tokens when needed.
            end
            if not item.missing then
                -- token text likewise comes from Source:slice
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

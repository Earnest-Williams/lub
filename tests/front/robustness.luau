local Source, parse, syntax
if _VERSION == "Luau" then
    Source = require("../../front/source")
    parse = require("../../front/parser")
    syntax = require("../../front/syntax")
else
    Source = dofile("front/source.luau")
    parse = dofile("front/parser.luau")
    syntax = dofile("front/syntax.luau")
end

local function check(bytes, label, firstCode, firstOffset, firstLimit)
    local source = Source.new(bytes)
    local tree, diagnostics, peak = parse(source, {resolve = true})
    assert(syntax.print(tree, source) == bytes, "round-trip: " .. label)
    local violations = syntax.check(tree, source)
    assert(#violations == 0, label .. ": " .. table.concat(violations, "; "))
    local first = diagnostics[1]
    assert((first and first.code) == firstCode, label .. ": " .. tostring(first and first.code))
    if firstOffset then
        assert(first.first == firstOffset and first.limit == firstLimit, label .. ": wrong span")
    end
    return tree, diagnostics, peak
end

local function deep(bytes, label, preservePrefix, firstOffset, firstLimit)
    local tree, diagnostics, peak = check(bytes, label, "nesting_too_deep", firstOffset, firstLimit)
    assert(#diagnostics == 1 and peak > 200, label)
    local tail = tree.children[#tree.children - 1]
    assert(tail.kind == "ErrorStat" and #tail.children > 0, label)
    for _, token in ipairs(tail.children) do
        assert(token.tag == "token" and not token.missing and token.kind ~= "eof", label)
    end
    assert(tree.children[#tree.children].kind == "eof" and tail.limit <= #bytes, label)
    if preservePrefix then
        assert(#tree.children == 4 and tree.children[1].kind == "LocalStat"
            and tree.children[2].kind == "EmptyStat" and tail.first == preservePrefix, label)
    else
        assert(#tree.children == 2, label)
    end
end

local function parentheses(source, n)
    return source .. string.rep("(", n) .. "1" .. string.rep(")", n)
end

local function good(bytes, label, expectedPeak)
    local _, diagnostics, peak = check(bytes, label)
    assert(#diagnostics == 0 and peak == expectedPeak, label .. ": nesting " .. peak)
end

local function mixed(n)
    return string.rep("do ", 40) .. "type Mixed = typeof({" .. parentheses("", n)
        .. "}); " .. string.rep("end ", 40)
end

good(parentheses("return ", 99), "oracle boundary", 100)
good(parentheses("return ", 100), "above oracle boundary, below parser limit", 101)
good(parentheses("return ", 199), "expression boundary", 200)
good(string.rep("do ", 200) .. string.rep("end ", 200), "block boundary", 200)
good("return " .. string.rep("{", 99) .. "1" .. string.rep("}", 99), "table boundary", 199)
good("type T = " .. string.rep("(", 199) .. "number" .. string.rep(")", 199), "type boundary", 200)
good("type T = " .. string.rep("(", 198) .. "number?" .. string.rep(")", 198), "optional type boundary", 200)
good(string.rep("do ", 50) .. parentheses("return ", 149) .. "; " .. string.rep("end ", 50),
    "mixed block and expression boundary", 200)
good(mixed(156), "all four constructs at the combined boundary", 200)
good("return a" .. string.rep(".a", 199), "iterative suffix boundary", 200)
good("return a" .. string.rep(" + a", 199), "iterative operator boundary", 200)

deep(string.rep("(", 100000), "100,000 opening parentheses", nil, 200, 201)
deep(parentheses("return ", 200), "expression overflow", nil, 207, 208)
deep(string.rep("do ", 201) .. string.rep("end ", 201), "block overflow")
deep("return " .. string.rep("{", 100) .. "1" .. string.rep("}", 100), "table overflow")
deep("type T = " .. string.rep("(", 200) .. "number" .. string.rep(")", 200), "type overflow")
deep("type T = " .. string.rep("(", 199) .. "number?" .. string.rep(")", 199) .. "@", "optional type overflow",
    nil, 214, 215)
deep("type T = " .. string.rep("{", 100) .. "number" .. string.rep("}", 100), "table type overflow")
deep(string.rep("do ", 50) .. parentheses("return ", 150) .. "; " .. string.rep("end ", 50),
    "combined overflow")
deep(mixed(157), "all four constructs above the combined boundary")
deep("return a" .. string.rep(".a", 200), "iterative suffix overflow", nil, 406, 407)
deep("return a" .. string.rep(" + a", 200), "iterative operator overflow", nil, 805, 806)
deep("return a" .. string.rep(" ^ a", 200), "recursive operator overflow")
deep("return " .. string.rep("not ", 200) .. "false", "unary overflow")
deep("return if x then x " .. string.rep("elseif x then x ", 200) .. "else x", "elseif overflow")
deep("function a" .. string.rep(".a", 200) .. "() end", "dotted declaration overflow")
local prefix = "local ok=1; "
deep(prefix .. "return " .. string.rep("(", 200) .. "1; @ \255 --[=[open", "single opaque remainder", #prefix)

check(string.rep("end ", 100000), "100,000 unmatched ends", "unexpected_token", 0, 3)
local chunks, state = {string.char(255)}, 0x13579BDF
for i = 1, 32768 do
    state = (state * 1664525 + 1013904223) % 4294967296
    chunks[i + 1] = string.char(math.floor(state / 16777216))
end
check(table.concat(chunks), "seeded random bytes", "unrecognized_byte", 0, 1)
local comment = "--[=[" .. string.rep("local x = 1\n", 90000)
check(comment, "unterminated long comment over 1 MiB", "unterminated_long_comment", 0, #comment)
check(string.rep(" \t-- comment\r\n", 10000), "trivia only")
check("", "empty input")
local _, ordinaryThenLimit = check("local previous = ; " .. parentheses("return ", 200),
    "preserve preceding diagnostics", "expected_expression", 17, 17)
assert(#ordinaryThenLimit == 2 and ordinaryThenLimit[2].code == "nesting_too_deep")
print("robustness cases passed (depth >100 cases are local-only, not sent to Luau oracle)")

return function(bytes)
    assert(#bytes == 1048576, "benchmark input must be exactly 1 MiB")
    local source = Source.new(bytes)
    local start = os.clock()
    local tree, diagnostics, _, resolution = parse(source, {resolve = true})
    assert(#resolution.references > 0)
    local printed = syntax.print(tree, source)
    local seconds = os.clock() - start
    assert(printed == bytes and #diagnostics == 0, diagnostics[1] and diagnostics[1].code or "benchmark differs")
    local violations = syntax.check(tree, source)
    assert(#violations == 0, table.concat(violations, "; "))
    assert(seconds < 60, "benchmark exceeded 60 seconds")
    print(string.format("%s: 1 MiB parsed, resolved and round-tripped in %.3f s; zero violations", _VERSION, seconds))
end

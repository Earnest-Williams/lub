local Source, scan
if _VERSION == "Luau" then
    Source = require("../../front/source")
    scan = require("../../front/trivia")
else
    Source = dofile("front/source.luau")
    scan = dofile("front/trivia.luau")
end

local function check(bytes, expected, remaining, dialect)
    local source, cursor = Source.new(bytes), 0
    for _, entry in ipairs(expected) do
        local token = assert(scan(source, cursor, dialect))
        assert(token.first == cursor and token.limit > cursor)
        assert(token.kind == entry[1] and token.diagnostic == entry[3])
        assert(source:slice(cursor, token.limit) == entry[2])
        cursor = token.limit
    end
    assert(scan(source, cursor, dialect) == nil)
    assert(source:slice(cursor, #bytes) == remaining)
end

check("", {}, "")
check("-x", {}, "-x")
check(" \t--hello\r\nname", {
    {"whitespace", " \t"}, {"line_comment", "--hello"}, {"whitespace", "\r\n"},
}, "name")
check("--[=broken\n", {{"line_comment", "--[=broken"}, {"whitespace", "\n"}}, "")
check("--[[]]--tail", {{"long_comment", "--[[]]"}, {"line_comment", "--tail"}}, "")
check("--[==[a]=]b\0\nc]==]x", {{"long_comment", "--[==[a]=]b\0\nc]==]"}}, "x", "lua51")
check("--[==[a]=]b\0\nc]==]x", {{"long_comment", "--[==[a]=]b", "unterminated_long_comment"}}, "\0\nc]==]x")
check("--a\0b\n", {{"line_comment", "--a\0b"}, {"whitespace", "\n"}}, "")
check("--[[x[[y]]", {{"long_comment", "--[[x[[y]]", "nested_long_bracket"}}, "", "lua51")
check("--[[x[[y]]", {{"long_comment", "--[[x[[y]]"}}, "")
check("--[=[x[[y]=]", {{"long_comment", "--[=[x[[y]=]"}}, "", "lua51")
check("#!lua\r\nx", {{"shebang", "#!lua\r"}, {"whitespace", "\n"}}, "x")
check("# note\nx", {{"shebang", "# note"}, {"whitespace", "\n"}}, "x", "lua51")
check("#", {{"shebang", "#"}}, "", "lua51")
check("# note", {}, "# note")
check(" #!lua", {{"whitespace", " "}}, "#!lua")
check("--[=[unfinished]]", {{"long_comment", "--[=[unfinished]]", "unterminated_long_comment"}}, "")
local whitespace = string.char(9, 10, 11, 12, 13, 32)
check(whitespace .. "x", {{"whitespace", whitespace}}, "x")
for level = 0, 64 do
    local equals = string.rep("=", level)
    local comment = "--[" .. equals .. "[body]" .. equals .. "]"
    check(comment .. "x", {{"long_comment", comment}}, "x")
end
print("trivia spans and long-comment diagnostics passed")

local Source, tokens
if _VERSION == "Luau" then
    Source = require("../../front/source")
    tokens = require("../../front/lexer")
else
    Source = dofile("front/source.luau")
    tokens = dofile("front/lexer.luau")
end

local function check(bytes, expected)
    local source = Source.new(bytes)
    local nextToken = tokens(source)
    local cursor, index = 0, 0
    while true do
        local token = assert(nextToken())
        assert(token.first == cursor and token.limit <= #bytes)
        if token.kind == "eof" then
            assert(cursor == #bytes and token.limit == cursor and nextToken() == nil)
            break
        end
        assert(token.limit > cursor)
        cursor, index = token.limit, index + 1
        if expected then
            local item = assert(expected[index])
            assert(token.kind == item[1] and source:slice(token.first, cursor) == item[2])
            assert(token.diagnostic == item[3])
        end
    end
    assert(not expected or index == #expected)
end

check("local _x9=42...x~= '--'--ok", {
    {"keyword","local"}, {"whitespace"," "}, {"identifier","_x9"}, {"symbol","="},
    {"decimal_digits","42"}, {"symbol","..."}, {"identifier","x"}, {"symbol","~="},
    {"whitespace"," "}, {"string","'--'"}, {"line_comment","--ok"},
})
check("'oops\nend", {{"string","'oops","unterminated_string"}, {"whitespace","\n"}, {"keyword","end"}})
local escaped = '"a' .. string.char(92,13,10,92,34) .. 'b"'
check(escaped, {{"string",escaped}})
check("~", {{"unrecognized","~","unrecognized_byte"}})
check("", {})
for byte = 0, 255 do
    check(string.char(byte))
    check("a" .. string.char(byte) .. "--\n.")
end
print("whole-source token stream passed")

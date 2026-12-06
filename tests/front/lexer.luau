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

check("local _x9=42 ...x~= '--'--ok", {
    {"keyword","local"}, {"whitespace"," "}, {"identifier","_x9"}, {"symbol","="},
    {"number","42"}, {"whitespace"," "}, {"symbol","..."}, {"identifier","x"}, {"symbol","~="},
    {"whitespace"," "}, {"string","'--'"}, {"line_comment","--ok"},
})
check("'oops\nend", {{"string","'oops","unterminated_string"}, {"whitespace","\n"}, {"keyword","end"}})
local escaped = '"a' .. string.char(92,13,10,92,34) .. 'b"'
check(escaped, {{"string",escaped}})
-- Numerals: Lua reads greedily, then validates; Luau adds _ and 0b.
for _, good in ipairs({"0", "42", "3.", ".5", "3.25", "1e10", "1E+5", "2.5e-3", ".5e2", "0x1F", "0XfF",
                "0x.8", "0x1.8p3", "0x1P-2", "0b1010", "1_000_000", "0xFF_FF", "0B1_0"}) do
    check(good, {{"number", good}})
end
for _, bad in ipairs({"1..2", "42...", "3x", "1e", "1e+", "0x", "0xg", "0b2", "1.2.3", "08z"}) do
    check(bad, {{"number", bad, "malformed_number"}})
end
check("a..5", {{"identifier","a"}, {"symbol",".."}, {"number","5"}})
check("x.y", {{"identifier","x"}, {"symbol","."}, {"identifier","y"}})
check("1 ..2", {{"number","1"}, {"whitespace"," "}, {"symbol",".."}, {"number","2"}})
-- Interpolated strings (simple cases)
check("`hello`", {{"interp_simple","`hello`"}})
check("`a{1}b`", {{"interp_begin","`a{1}b`"}})
check("`unterminated", {{"interp_simple","`unterminated","unterminated_interpolation"}})
check("`ab\ncd`", {{"interp_simple","`ab","unterminated_interpolation"}, {"whitespace","\n"}, {"identifier","cd"}, {"interp_simple","`","unterminated_interpolation"}})


-- Long strings, at any level, including unterminated ones.
check("[[a]]", {{"long_string","[[a]]"}})
check("[==[ ]] ]=] ]==]x", {{"long_string","[==[ ]] ]=] ]==]"}, {"identifier","x"}})
check("[[ it's -- not a comment ]]", {{"long_string","[[ it's -- not a comment ]]"}})
check("[=[ open", {{"long_string","[=[ open","unterminated_long_string"}})
check("[=x", {{"symbol","[","invalid_long_bracket"}, {"symbol","="}, {"identifier","x"}})
check("t[1]", {{"identifier","t"}, {"symbol","["}, {"number","1"}, {"symbol","]"}})
-- \z skips whitespace, newlines included, inside a quoted string.
local zap = '"a' .. string.char(92) .. 'z\r\n  \n\tb"'
check(zap, {{"string", zap}})
-- Lua 5.4 and Luau operators.
check("a//b<<1>>c&d|e~f::g", {{"identifier","a"}, {"symbol","//"}, {"identifier","b"},
    {"symbol","<<"}, {"number","1"}, {"symbol",">>"}, {"identifier","c"}, {"symbol","&"},
    {"identifier","d"}, {"symbol","|"}, {"identifier","e"}, {"symbol","~"}, {"identifier","f"},
    {"symbol","::"}, {"identifier","g"}})
check("x+=1 y//=2 s..=t f:()->T? @native", {{"identifier","x"}, {"symbol","+="},
    {"number","1"}, {"whitespace"," "}, {"identifier","y"}, {"symbol","//="}, {"number","2"},
    {"whitespace"," "}, {"identifier","s"}, {"symbol","..="}, {"identifier","t"},
    {"whitespace"," "}, {"identifier","f"}, {"symbol",":"}, {"symbol","("}, {"symbol",")"},
    {"symbol","->"}, {"identifier","T"}, {"symbol","?"}, {"whitespace"," "}, {"symbol","@"},
    {"identifier","native"}})
check("`", {{"interp_simple","`","unterminated_interpolation"}})
check("", {})
for byte = 0, 255 do
    check(string.char(byte))
    check("a" .. string.char(byte) .. "--\n.")
end
print("whole-source token stream passed")

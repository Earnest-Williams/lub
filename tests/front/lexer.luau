local Source, tokens
if _VERSION == "Luau" then
    Source = require("../../front/source")
    tokens = require("../../front/lexer")
else
    Source = dofile("front/source.luau")
    tokens = dofile("front/lexer.luau")
end

local function check(bytes, expected, eofDiagnostic, dialect)
    local source = Source.new(bytes)
    local nextToken = tokens(source, dialect)
    local cursor, index = 0, 0
    while true do
        local token = assert(nextToken())
        assert(token.first == cursor and token.limit <= #bytes)
        if token.kind == "eof" then
            assert(cursor == #bytes and token.limit == cursor and nextToken() == nil)
            if expected then assert(token.diagnostic == eofDiagnostic) end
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
                "0b1010", "1_000_000", "0xFF_FF", "0B1_0"}) do
    check(good, {{"number", good}})
end
for _, bad in ipairs({"1..2", "42...", "3x", "1e", "1e+", "0x", "0xg", "0b2", "1.2.3", "08z", "0x1p4"}) do
    check(bad, {{"number", bad, "malformed_number"}})
end
for _, dialect in ipairs({"luau", "lua51"}) do
    for _, head in ipairs({"0x1", "1e2", "0x1e", ".5e1"}) do
        check(head .. "..2", {{"number", head}, {"symbol", ".."}, {"number", "2"}}, nil, dialect)
    end
    check("0x.8", {{"number", "0x", "malformed_number"}, {"number", ".8"}}, nil, dialect)
    check("0x1.8p3", {{"number", "0x1"}, {"number", ".8p3", "malformed_number"}}, nil, dialect)
    check("0x1P-2", {{"number", "0x1P", "malformed_number"}, {"symbol", "-"}, {"number", "2"}}, nil, dialect)
end
check("0b1..2", {{"number", "0b1"}, {"symbol", ".."}, {"number", "2"}})
check("0x1p4", {{"number", "0x1p4"}}, nil, "lua51")
check("a..5", {{"identifier","a"}, {"symbol",".."}, {"number","5"}})
check("x.y", {{"identifier","x"}, {"symbol","."}, {"identifier","y"}})
check("1 ..2", {{"number","1"}, {"whitespace"," "}, {"symbol",".."}, {"number","2"}})
check("`hello`", {{"interp_simple","`hello`"}})
check("``", {{"interp_simple","``"}})
check("`a{1}b`", {{"interp_begin","`a{"}, {"number","1"}, {"interp_end","}b`"}})
check("`{a}{b}{c}`", {{"interp_begin","`{"}, {"identifier","a"}, {"interp_mid","}{"},
    {"identifier","b"}, {"interp_mid","}{"}, {"identifier","c"}, {"interp_end","}`"}})
check("`a{({{{1}}})}b`", {{"interp_begin","`a{"}, {"symbol","("}, {"symbol","{"},
    {"symbol","{"}, {"symbol","{"}, {"number","1"}, {"symbol","}"}, {"symbol","}"},
    {"symbol","}"}, {"symbol",")"}, {"interp_end","}b`"}})
check("`a{`b{c}d`}e`", {{"interp_begin","`a{"}, {"interp_begin","`b{"},
    {"identifier","c"}, {"interp_end","}d`"}, {"interp_end","}e`"}})
check([=[`a{f("`")}b`]=], {{"interp_begin","`a{"}, {"identifier","f"},
    {"symbol","("}, {"string",'"`"'}, {"symbol",")"}, {"interp_end","}b`"}})
check([=[`a{f("}")}b`]=], {{"interp_begin","`a{"}, {"identifier","f"},
    {"symbol","("}, {"string",'"}"'}, {"symbol",")"}, {"interp_end","}b`"}})
check("`a{-- }\n1}b`", {{"interp_begin","`a{"}, {"line_comment","-- }"},
    {"whitespace","\n"}, {"number","1"}, {"interp_end","}b`"}})
check("`a{[[}]]}b`", {{"interp_begin","`a{"}, {"long_string","[[}]]"}, {"interp_end","}b`"}})
check([=[`\{x}\``]=], {{"interp_simple",[=[`\{x}\``]=]}})
check([=[`\u{E9}`]=], {{"interp_simple",[=[`\u{E9}`]=]}})
local escapedNewline = "`a" .. string.char(92, 13, 10) .. "b`"
check(escapedNewline, {{"interp_simple",escapedNewline}})
local zapInterp = "`a" .. string.char(92) .. "z \n\t b`"
check(zapInterp, {{"interp_simple",zapInterp}})
check("`unterminated", {{"interp_simple","`unterminated","unterminated_interpolation"}})
check("`ab\ncd`", {{"interp_simple","`ab","unterminated_interpolation"}, {"whitespace","\n"},
    {"identifier","cd"}, {"interp_simple","`","unterminated_interpolation"}})
local escapedTick = "`a" .. string.char(92) .. "`"
check(escapedTick, {{"interp_simple",escapedTick,"unterminated_interpolation"}})
check("`a{", {{"interp_begin","`a{"}}, "unterminated_interpolation")
check("`a{1", {{"interp_begin","`a{"}, {"number","1"}}, "unterminated_interpolation")
check("`a{1}", {{"interp_begin","`a{"}, {"number","1"}, {"interp_end","}","unterminated_interpolation"}})
check("`a{1}tail\nname", {{"interp_begin","`a{"}, {"number","1"},
    {"interp_end","}tail","unterminated_interpolation"}, {"whitespace","\n"}, {"identifier","name"}})
check("`a{{1}b`", {{"interp_begin","`a{{","invalid_interpolation_brace"},
    {"number","1"}, {"interp_end","}b`"}})
check("{`a{1}b`}", {{"symbol","{"}, {"interp_begin","`a{"}, {"number","1"}, {"interp_end","}b`"}, {"symbol","}"}})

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
    {"symbol","<"}, {"symbol","<"}, {"number","1"}, {"symbol",">"}, {"symbol",">"}, {"identifier","c"}, {"symbol","&"},
    {"identifier","d"}, {"symbol","|"}, {"identifier","e"}, {"symbol","~"}, {"identifier","f"},
    {"symbol","::"}, {"identifier","g"}})
check("x+=1 y//=2 s..=t f:()->T? @native", {{"identifier","x"}, {"symbol","+="},
    {"number","1"}, {"whitespace"," "}, {"identifier","y"}, {"symbol","//="}, {"number","2"},
    {"whitespace"," "}, {"identifier","s"}, {"symbol","..="}, {"identifier","t"},
    {"whitespace"," "}, {"identifier","f"}, {"symbol",":"}, {"symbol","("}, {"symbol",")"},
    {"symbol","->"}, {"identifier","T"}, {"symbol","?"}, {"whitespace"," "}, {"symbol","@"},
    {"identifier","native"}})
check("`", {{"interp_simple","`","unterminated_interpolation"}})
check("#!/usr/bin/env luau\nreturn 1", {{"shebang", "#!/usr/bin/env luau"}, {"whitespace", "\n"},
    {"keyword", "return"}, {"whitespace", " "}, {"number", "1"}})
check("#!/usr/bin/env lua", {{"shebang", "#!/usr/bin/env lua"}}, nil, "lua51")
check("x\n#!", {{"identifier", "x"}, {"whitespace", "\n"}, {"symbol", "#"}, {"unrecognized", "!", "unrecognized_byte"}})
check("[[x[[y]]", {{"long_string", "[[x[[y]]", "nested_long_bracket"}}, nil, "lua51")
check("[[x[[y]]", {{"long_string", "[[x[[y]]"}})
check("[=[x[[y]=]", {{"long_string", "[=[x[[y]=]"}}, nil, "lua51")
check("#!", {{"symbol", "#"}, {"unrecognized", "!", "unrecognized_byte"}})
check("#!", {{"shebang", "#!"}}, nil, "lua51")
check("[[x\0y]]", {{"long_string", "[[x", "unterminated_long_string"},
    {"unrecognized", "\0", "unrecognized_byte"}, {"identifier", "y"}, {"symbol", "]"}, {"symbol", "]"}})
check("[[x\0y]]", {{"long_string", "[[x\0y]]"}}, nil, "lua51")
check("", {})
for byte = 0, 255 do
    check(string.char(byte))
    check("a" .. string.char(byte) .. "--\n.")
end
print("whole-source token stream passed")

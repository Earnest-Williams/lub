local check
if _VERSION == "Luau" then
    check = require("./roundtrip_check")
else
    check = dofile("tests/front/roundtrip_check.luau")
end

local cases = {
    "",
    " \t-- tail\r\n",
    "return -- eof comment",
    "(",
    "x[",
    "a:",
    "a.",
    "return x::",
    "return (1",
    "return 1 +",
    "local a = 1; )",
    "local a = 1; )\nreturn a",
    [[return `a{f("`")}b`]],
    "return `a{1",
    "f(",
    "[==[open",
    "--[=[open",
    string.char(0, 255, 195, 169) .. "\r\n",
    "type T = number",
}
for index, bytes in ipairs(cases) do
    assert(check("lossless regression " .. index, bytes))
end
print(#cases .. " lossless regressions passed")

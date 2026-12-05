local Source
if _VERSION == "Luau" then
    Source = require("../../front/source")
else
    Source = dofile("front/source.luau")
end

local function positions(bytes, expected)
    local source = Source.new(bytes)
    assert(#expected == #bytes + 1)
    for offset = 0, #bytes do
        local line, column = source:position(offset)
        assert(line == expected[offset + 1][1] and column == expected[offset + 1][2])
    end
end

positions("", {{1,1}})
positions("a\r\nb\n\rc\r\r\n\n", {
    {1,1}, {1,2}, {1,3}, {2,1}, {2,2}, {2,3},
    {3,1}, {3,2}, {4,1}, {4,2}, {5,1}, {6,1},
})
local bytes = string.char(0, 195, 169, 255)
positions(bytes, {{1,1}, {1,2}, {1,3}, {1,4}, {1,5}})
local source = Source.new(bytes)
for split = 0, #bytes do
    assert(source:slice(0, split) .. source:slice(split, #bytes) == bytes)
end
assert(source:slice(1, 3) == string.char(195, 169))
assert(source:slice(4, 4) == "")
for _, offset in ipairs({-1, 5, 1.5, 0/0, "0"}) do
    assert(not pcall(source.position, source, offset))
    assert(not pcall(source.slice, source, 0, offset))
end
assert(not pcall(source.slice, source, 3, 2))
print("source positions and spans passed")

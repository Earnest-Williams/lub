-- Byte offsets are zero-based. Spans are half-open and may end at EOF.
local Source = {}
Source.__index = Source

function Source.new(bytes)
    local starts = {0}
    local offset = 0
    while offset < #bytes do
        local first = string.byte(bytes, offset + 1)
        offset = offset + 1
        if first == 10 or first == 13 then
            local second = string.byte(bytes, offset + 1)
            if (first == 10 and second == 13) or (first == 13 and second == 10) then
                offset = offset + 1
            end
            starts[#starts + 1] = offset
        end
    end
    return setmetatable({bytes = bytes, starts = starts}, Source)
end

local function checkOffset(bytes, offset)
    assert(type(offset) == "number" and offset >= 0 and offset <= #bytes
        and offset == math.floor(offset), "invalid source offset")
end

function Source:slice(first, limit)
    checkOffset(self.bytes, first)
    checkOffset(self.bytes, limit)
    assert(first <= limit, "reversed source span")
    return string.sub(self.bytes, first + 1, limit)
end

-- Diagnostic lines and byte columns are one-based. Both bytes in a
-- two-byte newline belong to the preceding line.
function Source:position(offset)
    checkOffset(self.bytes, offset)
    local low, high = 1, #self.starts
    while low < high do
        local mid = math.floor((low + high + 1) / 2)
        if self.starts[mid] <= offset then
            low = mid
        else
            high = mid - 1
        end
    end
    return low, offset - self.starts[low] + 1
end

return Source

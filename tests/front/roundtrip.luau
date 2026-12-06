if _VERSION == "Luau" then
    error("Luau has no file I/O; run python3 tests/front/roundtrip.py PATH_TO_LUAU FILE...")
end

local check = dofile("tests/front/roundtrip_check.luau")
assert(arg and #arg > 0, "pass at least one source file")
local passed = 0
for _, path in ipairs(arg) do
    local file, message = io.open(path, "rb")
    if not file then
        print("cannot read " .. path .. ": " .. message)
    else
        local bytes = file:read("*a")
        file:close()
        if check(path, bytes) then passed = passed + 1 end
    end
end
print(string.format("%d/%d files round-tripped with zero violations", passed, #arg))
assert(passed == #arg, "round-trip or tree invariant failure")

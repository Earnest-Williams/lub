# Ordinary numeric values on Linux x86-64

Use a 16-byte tagged value with an eight-byte tag followed by an aligned
eight-byte payload. Store signed integers directly as int64 and floats as
binary64. An integer can therefore survive assignment without passing
through floating point. This is an in-memory layout. Serialisation and
the treatment of object references require separate decisions.

Lua 5.1 and Luau observe doubles. An implicit crossing accepts an integer
from −2^53 through +2^53 inclusive. Outside that interval it reports an
error, even for an exactly representable even integer. Apply the same rule
to arguments, results and observed table entries.

The C fixture in tests/abi is an independently compiled layout and numeric
boundary oracle for the future Lub implementation. Its two numeric tag
values are fixture-local. Run python3 tools/check.py on Linux x86-64.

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

The C/assembly call fixture checks the 16-byte value in registers and
distinguishes two System V AMD64 cases. At entry to an ordinary function
in these tests, `(rsp + 8) % 16 == 0` because `call` pushed a return
address. This is not a process-entry rule. A by-value `MEMORY` argument
goes on the stack without consuming an integer argument register. A
`MEMORY` result instead uses caller-provided storage: the caller passes
its address in `rdi` and the callee returns that address in `rax`.
The fixture tests the host ABI, not generated Lub code.

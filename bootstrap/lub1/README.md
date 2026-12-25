# The native S3 compiler

Build the compiler with the frozen assembly seed, then feed it one S3
chunk on standard input. It writes a Linux x86-64 ELF to standard output.
The optional second argument to the build helper is an already-built
`lub0` executable; without it the helper assembles the development seed
with GNU `as` and `ld`. Neither tool is invoked by the resulting compiler.

```sh
sh tools/build_lub1.sh /tmp/lub1
printf 'systems function main(): i32 return 42 end\n' | /tmp/lub1 > /tmp/answer
chmod +x /tmp/answer
/tmp/answer
```

The manifest fixes the order of the S3 source units. The compiler scans
source into tokens and collects global declarations before compiling
bodies, so function calls and static references can point forward. Scope
and expression checks precede publication; a rejected chunk writes no
ELF. The compiler first tries [verified P2 lowering](../../docs/p2-native.md)
for each function. The bootstrap gate requires this path for every
function in the compiler manifest. Unsupported forms in other programs
can still use direct x86-64 emission. Both paths use frame slots for
locals, System V register arguments and separate branches for traps.
For a chunk that starts with `--!lub` it also compiles the M1 forms in
[the M1 note](../../docs/j6-m1.md): records, checked results and DWARF
line and frame tables. Linux
entry, raw I/O and trap delivery live in the platform stub unit. The build
helper resolves the manifest's `@platform` slot to `linux.lub`, or to the
file named by `LUB1_PLATFORM_UNIT`. The unit supplies native stubs and may
check the planned image limits before the platform-independent writer
emits the ELF. J1 supplied the Linux unit; J2 added the Eidolon unit,
`platform/eidolon/s3.lub`, which `tools/build_lub1_eidolon.sh` selects.

Output uses a read-only header and constant segment at `0x60000000`,
then an executable segment, an optional writable static segment and a
non-executable stack descriptor. Initialized statics are set before
main runs; large arrays reserve zero-filled image space without adding
it to the file. The compiler does not record host paths or time.

J1's corpus runs on Linux. Every test ELF that fits Eidolon's pinned
image limits is checked against its real loader; the two 1 GiB static
fixtures still run on Linux, and the differential test checks their
segment layout and counts the exemptions. This is not an Eidolon
platform build or a proof that the compiler itself fits a native Eidolon
launch: the current stage uses large statically sized compiler scratch
arenas.

## J7: typed intrinsics

On Linux, build the compiler for either `LUB1_HARDWARE_PROFILE=scalar`
(the default) or `LUB1_HARDWARE_PROFILE=avx2`, using the same tool as above.
The profile is a build input to the compiler, not a source directive or a
CPU probe. The compiler itself does not need AVX2 to emit AVX2 machine
code. Its AVX2 output must run on a machine with usable AVX2.

In `--!lub` chunks the profile enables these operations:

| Operation | Inputs | Result |
| --- | --- | --- |
| `x86_64.avx2.loadu` | Byte view, start index | `x86_64.avx2.v256` |
| `x86_64.avx2.xor` | Two `v256` values | `v256` |
| `x86_64.avx2.storeu` | Mutable byte view, start index, `v256` | None |

The view check covers all 32 bytes before the load or store. Values are
local or temporary only, with no scalar conversion, aggregate storage,
pointer/view target, or vector arguments and returns. The bootstrap
compiler uses eight YMM registers and refuses excess pressure rather
than spilling. It checks register liveness across each call, including
branches and loop back edges, and clears upper lanes before calls and
returns in vector-using routines. These intrinsics do not change S3.

`python3 tests/j7/check_avx2.py` builds and runs both XOR variants against
independently generated reference cases, and checks the rejection paths
and emitted instructions. This is the Linux portion of J7; it does not
test Eidolon's YMM state handling or controller promotion.

## L8: systems types

In `--!lub` chunks the compiler also accepts every integer width
(`i8` to `u64`, `isize`, `usize`), pointers (`*T`, `?*T`, `*const T`),
arrays (`[N]T`) and views (`[]T`) of any element type, and function
values (`fn(...)`, `?fn(...)`) with indirect calls. `types.lub` holds the
derived types, a place-based postfix compiler for `.field`, `.*`, `[i]`,
`:view()`, `:sub()` and calls, and the width-generic integer operations.
S3 chunks compile exactly as before, and the compiler's own sources stay
inside S3. See [What `lub1` implements](../../docs/spec/systems-types.md#what-lub1-implements).

```sh
python3 tests/l8/check_systems.py /tmp/lub1 /path/to/elf-admit --eidolon-compiler /tmp/lub1-eidolon
python3 tests/l8/integer_oracle.py /tmp/lub1 --seed 1
```

## L9: floating point

`float.lub` adds `f32` and `f64`. Values travel in `%rax` as bit
patterns and are operated on in `%xmm14` and `%xmm15`, which the AVX2
profile never allocates. Literals are converted with exact integer
arithmetic, so the compiler itself stays inside S3. `m1.lub` classifies
each eightbyte as INTEGER, SSE or padding for arguments, results and the
incoming register save area. Results do not depend on the caller's
`MXCSR` or x87 control word: see [the ABI](../../docs/spec/abi-x86-64.md)
for the per-function guard.

```sh
python3 tests/l9/check_float.py /tmp/lub1 /path/to/elf-admit --eidolon-compiler /tmp/lub1-eidolon
python3 tests/l9/float_oracle.py /tmp/lub1 --seed 1
```

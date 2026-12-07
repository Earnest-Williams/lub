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
ELF. The bootstrap back end emits x86-64 directly, with frame slots for
locals, System V register arguments and separate branches for traps.
For a chunk that starts with `--!lub` it also compiles the M1 forms in
[the M1 note](../../docs/j6-m1.md): records, checked results and DWARF
line and frame tables. It does not produce M1's typed IR. Linux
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

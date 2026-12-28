# Eidolon target for the native S3 compiler

Build the Linux-hosted compiler for the Eidolon target with the frozen
seed, then compile S3 source on standard input:

```sh
sh tools/build_lub1_eidolon.sh build/lub1-eidolon
build/lub1-eidolon < program.lub > program.elf
elf-admit program.elf
```

This driver selects the Eidolon unit through the same manifest slot used
for the Linux unit. It changes no S3 parser, code generation, ELF writer
or seed. The compiler executable built by the command is still a Linux
tool. Running the compiler itself on Eidolon is not part of J2.

The default Linux driver retains the full 1 GiB S3 static-storage limit.
The Eidolon unit checks the planned file against the ABI pin's 4 MiB
image window and the whole image against its 512 MiB program range
before writing an ELF. File bytes therefore occupy at most 1,024 image
pages. Zero-filled statics past them are mapped by Eidolon as anonymous
memory and charged to the launch's memory budget, so a program with
large statics needs `run --memory` at least that large. The language validates
the whole program before these checks: an S3 refusal is never renamed to
a platform refusal. A platform refusal exits 1, writes
`lub1: platform limit exceeded at byte N` to standard error (where
`N` is the input size in bytes), and emits no ELF.

## Native entry and I/O

The [convergence plan][plan] specifies the ABI. At entry the stub checks
the startup version, argument and capability counts. It exits 125 on
refusal. It subtracts eight bytes from the entry stack pointer before
calling the static initializer and `main`, and returns neither on
refusal nor after `main`.

The stubs are written in [`s3.S`](s3.S); `emit_s3_stubs.py` assembles
it into `platform_stubs()` in `s3.lub`, which the frozen seed compiles,
and `emit_s3_stubs.py --check` (run by the J2 workflow) fails when the
two disagree.

The stub sets the common stack-limit register `r15` to `0x10020d000`,
16 KiB above the bottom of the mapped stack. Only the platform code
uses the first 96 bytes for five handle/cursor pairs and two write words.

Read grants are descriptors in grant order, 0, 3, 4 and 5. Each file
has its own byte offset. Reads transfer at most 4,096 bytes. Missing
grants return -1 even for empty views. Granted empty reads return zero.

Descriptor 6 enumerates the immediate children of the granted directory
in path order. Each nonempty read requires at least 96 bytes and returns
one 96-byte little-endian record. Generation and byte size are u64 at
offsets 0 and 8. Kind (1 file, 2 directory) and name length are u32 at
16 and 20. The name occupies up to 72 bytes at 24. Restart the listing
with a new launch if the generation changes. A short buffer returns -1
without advancing. The native call reports both end and refusal as zero.
Listing a name grants no access to its contents.

When the launch grants a file for writing, `sys_write` on 1 builds that
file's proposed new contents (`GU_CAP_WRITE`): the launch's first write
replaces them and later writes append (`GU_WRITE_APPEND`), each in
4,096-byte calls, so a program can stream its output. The foreground draft is bounded by the kernel's
operator policy. Past that limit the write
returns `-1`. Eidolon kernels before the append mode (the J0 ABI pin
among them) refuse every write after the first, which still serves a
build-handoff trial's single result (Eidolon J7). The staged contents
are offered to the operator at a normal exit, as before. Otherwise
`sys_write` on 1 and 2 uses the same console and splits writes at 4,096
bytes. Even an empty write checks the grant. Zero means success for
`GU_OUTPUT`; a returned refusal becomes `-1`. Budget exhaustion is
different at the pin: it ends the worker with `reason=fault` and
`detail=output-limit`, rather than returning a result. The resident
renders nonprintable bytes other than tab and newline as `?`; it is not
a raw stream. Other descriptors are refused. The trap stub attempts the
same diagnostic and exits 134 even if a console grant is absent.
An ordinary exit is masked to eight bits, so status 134 alone is not a
trap report.

The stub bytes can be checked with an independent x86 disassembler.
The first 4-byte displacement in the entry stub goes to the static
initializer, and the second to `main`; the other stub branches are
internal. The stub uses `int 0x80` for native I/O and exit and does not
expect any caller-saved register to survive it.

## Verification

The **Eidolon S3 platform** workflow checks all original S3 fixtures and
3,000 generated or mutated cases per seed (1 and 20261205). It checks
compile-time refusals against the independent model, builds each
accepted input twice, runs pinned Eidolon's `elf-admit` on each output,
and disassembles the entire file-backed executable segment with
GNU `objdump`. It distinguishes a real `syscall` instruction from
the same two bytes in an immediate operand. It also checks the exact
512 MiB program-range boundary and reports the two 1 GiB platform refusals
separately from S3 language refusals.

The optional Q35 smoke test exercises the emitted programs directly
using the ABI pin's existing guest test entry points. Use a fresh build
directory for the pinned guest image. The test requires QEMU/OVMF and
Eidolon's normal native launch build prerequisites:

```sh
# EIDOLON_ABI: a checkout at EIDOLON_ABI_PIN from j0-shared-admission.yml.
# EFI_BUILD: an absolute output directory for that pinned checkout.
# ELF_ADMIT: the admission tool built against the same ABI pin.
make -C "$EIDOLON_ABI" OUT="$EFI_BUILD" "$EFI_BUILD/guest-native-launch/BOOTX64.EFI"
python3 tests/bootstrap/check_eidolon_s3_runtime.py \
    build/lub1-eidolon "$ELF_ADMIT" "$EIDOLON_ABI" "$EFI_BUILD"
```

The tests cover both NVMe sector sizes, two read grants in order,
offsets and EOF, chunked output, console refusals in children,
normal exits and checked traps, stack exhaustion, and the pinned
output-budget fault. This is Q35 emulation evidence, not physical
hardware timing or the full J4 corpus run.

[plan]: https://github.com/Earnest-Williams/eidolon/blob/130b108a36c06e97ae77e2b0f2cd74bb345a8b35/docs/lub-convergence.md

## Native compiler build-job variant (J8)

The native compiler variant emits its own output to the build handoff,
not the console. It uses the [J5 manifest and calls][handoff-abi] as
defined at Eidolon ABI pin `6f7091575fa6dc106eedeacb093b2652bdb664d3`.
The pin update from M1 changes resident launch policy constants and
page-table recycling; the handoff call numbers, mailbox, stack
addresses, artifact limits and capability records are unchanged.
Neither compiler variant depends on Eidolon's `main` at build time.

Generate its host-side emitter and compiler source, then use the
emitter to build the compiler:

```sh
python3 platform/eidolon/emit_handoff_source.py --platform-unit > build/handoff-platform.lub
LUB1_PLATFORM_UNIT="$PWD/build/handoff-platform.lub" sh tools/build_lub1.sh build/host-handoff
python3 platform/eidolon/emit_handoff_source.py > build/lub1-handoff.lub
build/host-handoff < build/lub1-handoff.lub > build/lub1.elf
elf-admit build/lub1.elf
```

The source generator uses GNU `as`, `objcopy` and `nm` to turn the
checked-in entry assembly into the host emitter's platform slot. The
compiler source itself keeps the ordinary target emitter; otherwise
every candidate would receive a compiler-specific entry stub. The
generated compiler checks for two ordered file-read grants and exactly
one handoff grant. It compiles the first file, reads the second as a
declared input for the manifest, and computes all three SHA-256 digests
in Lub. It copies output through mailbox chunks, seals only after a
successful compilation, and reports no binary output on the console.
Its diagnostics (standard error) go to the console only when the build
job also grants the console, as Eidolon's workbench builds do, and are
dropped otherwise; they never reach the artifact, the manifest or the
exit status. A refusal is a nonzero exit with no retained artifact.
The ordinary Eidolon target unit still emits the same candidate shape;
only the compiler executable is built with the build-job variant.

CI verifies the SHA-256 implementation against independently known
answers and host hashing across padding and chunk boundaries, reproduces
the native compiler ELF twice and requires the pinned resident's
admission. Eidolon's J8 gate actually runs the build job and compares the
sealed bytes against the Linux-hosted compiler's output.

[handoff-abi]: https://github.com/Earnest-Williams/eidolon/blob/6f7091575fa6dc106eedeacb093b2652bdb664d3/guest/build_handoff.h

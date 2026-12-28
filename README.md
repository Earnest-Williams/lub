# Lub

<p align="center"><img src="docs/art/bootstrap.webp" width="240" alt="Bootstrap, Lub’s horned Forge-Imp, holds a hammer and rolled plans with a glowing coal in its furnace belly"></p>

Lub (Lua, Lub) brings Lua and Luau together with a typed systems tier and
Terra-style compile-time staging.

- **Ordinary Lua, Luau and Lub** compile to bytecode for a VM written in
  Lub. A LuaJIT-style FFI lets ordinary code call declared native
  functions and work with native data layouts. JIT compilation is planned
  for later.
- **Systems-tier Lub** compiles ahead of time to machine code. A small,
  fast compiler in the spirit of TinyCC emits machine code directly or
  emits assembly. Lub source is never translated into C.
- **Native bootstrap.** A small x86-64 seed builds a compiler written in a
  systems-tier subset of Lub. That compiler rebuilds itself byte for byte
  and builds the VM. The bootstrap and build use no C or C++ tools,
  runtimes or prebuilt objects. Linux is the initial host OS.

Linux x86-64 comes first, then [Eidolon](https://github.com/Earnest-Williams/eidolon).
The long-term goal is a Lub-only Eidolon build alongside the Clang build.

## Design and specification

The design is the product at this stage. Read these first:

- **[Lub design](docs/design.md), version 0.2 (23 December 2026):** what
  the language is, the two tiers, the compiler, determinism, bootstrap and
  milestones. Its version history is at the end.
- **[Technical roadmap](docs/roadmap.md):** the phases P0–P12 and what each
  must prove.
- **[Decisions](docs/decisions/):** recorded choices, numbered.
- **Specifications** in [`docs/spec/`](docs/spec/). Each file states its
  own status; the ones `lub1` implements say how much.

| Specification | Status | Implemented by |
| --- | --- | --- |
| [Systems-tier types](docs/spec/systems-types.md) | Draft for M1 | `lub1`: integers, floats, pointers, arrays, views, records, function values, statics |
| [Systems-tier errors](docs/spec/systems-errors.md) | Draft for M1 | `lub1`: error unions, `try`, `catch`, error values, `defer`, `errdefer` |
| [x86-64 ABI](docs/spec/abi-x86-64.md) | Draft for M1 | `lub1`, checked against GCC and Clang callers |
| [Bootstrap subset](docs/spec/bootstrap-subset.md) | Draft; S1–S3 implemented | `lub0` (the seed) and `lub1` |
| [Lub IR](docs/spec/ir.md) | Decided ([0004](docs/decisions/0004-ir-and-library-profile.md)); partly implemented | `lub1`'s P2 back end ([note](docs/p2-native.md)) |
| [Arrays and tables](docs/spec/arrays.md) | Partly agreed | Scalar systems kernels in [`systems/array.lub`](systems/array.lub) |
| [Library profile](docs/spec/library-profile.md) | Decided ([0004](docs/decisions/0004-ir-and-library-profile.md)) | Not yet |
| [Compile-time staging](docs/spec/staging.md) | Proposed for P3 | Not yet |
| [Ordinary-tier bytecode](docs/spec/bytecode.md) | Proposed for P5 | Not yet |
| [Syntax tree](docs/spec/syntax-tree.md) | P1 contract, checked against pinned upstream Luau | The P1 front end in [`front/`](front/) |
| [Shell command parser](docs/spec/shell-command-parser.md) | Prototype specification | Not yet |

## What works today

The [Eidolon S3 platform](platform/eidolon/README.md) exposes four ordered
file inputs, directory records on descriptor 6 and streamed file output
when granted by the kernel.

- **`lub0`**, the x86-64 assembly seed, compiles S3, the last level of the
  [bootstrap subset](docs/spec/bootstrap-subset.md), straight to a static
  ELF: functions and calls, `i32`, `i64`, `bool`, `u8` and `usize`,
  checked and wrapping integer arithmetic, static arrays, bounds-checked
  byte views, string literals and raw system calls. See
  [bootstrap/README.md](bootstrap/README.md).
- **`lub1`**, the native compiler written in S3, rebuilds itself byte for
  byte ([fixed-point gate](docs/roadmap.md#p2a-native-compiler-fixed-point-m2))
  and compiles M1 systems-tier chunks for Linux and for
  [Eidolon](https://github.com/Earnest-Williams/eidolon), which runs it
  inside its own sandboxes.
- **Not yet:** the Lub VM, the ordinary tier, staging and the shell.

## Licence

MIT. See [LICENSE](LICENSE).

# Lub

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

Status: design only. See [docs/design.md](docs/design.md).

## Licence

MIT. See [LICENSE](LICENSE).

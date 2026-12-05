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

The native fixed point and Lub VM are goals, not delivered milestones.
See [docs/design.md](docs/design.md) and the
[technical roadmap](docs/roadmap.md) for what each stage must prove.

## Licence

MIT. See [LICENSE](LICENSE).

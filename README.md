# Lub

Lua, Lub. A superset of Lua and Luau with a typed systems tier and
Terra-style compile-time staging, compiled by a small toolchain that can
build itself.

- Lua code works. Luau code works. Lub adds the systems tier.
- One front end: systems-tier code to machine code, ordinary code to
  bytecode for a VM written in the systems tier.
- Reproducible builds and a byte-identical self-compiled fixed point.
- Platforms: Linux x86-64 first, then [Eidolon](https://github.com/Earnest-Williams/eidolon).

Status: design only. See [docs/design.md](docs/design.md) and the
proposed [technical roadmap](docs/roadmap.md).

## Licence

MIT. See [LICENSE](LICENSE).

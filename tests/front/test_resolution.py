from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from compare import compare_lexical_references, dump_batch
from oracle import LUAU_AST, ROOT, luau_tree

LUAU_CASES = (
    ("local x = 1 type function f() return x end", 1),
    ("local x type function f() return function() return x end end", 1),
    ("local x type function f(p: typeof(x)): typeof(x) return p end", 2),
    ("type function f(p) local function g() return p end return g() end", 0),
    (
        "type function f(p) type function g() return function() return p end end "
        "local function h() return p end return h() end",
        1,
    ),
    ("local p type function f(p) local p=p return p end", 0),
    ("local x type function f() local x=x return x end", 1),
    ("local x type function f() x = 2 end", 1),
    ("type function f() return x end", 0),
    (
        "type function outer(t) return helper(t) end "
        "type function helper(t) return t end local result: outer<number> = 1",
        0,
    ),
    (
        "local helper type function outer(t) return helper(t) end "
        "type function helper(t) return t end",
        1,
    ),
    ("local f local function f(p: typeof(f)) return f, p end", 0),
    ("local t = {}; function t.f:g(x) return self, x end", 0),
    ("local t = {}; function t:g(self) return self end", 0),
    ("local a = 'x\\\ry'\nlocal function f() return a end", 0),
)

LUA51_CLOSURE = """
local x = external
local function f(p)
    return function(q)
        return x, p, q, missing
    end
end
return f
"""


def main() -> None:
    arg = argparse.ArgumentParser(
        description="Check lexical resolution with independent tools"
    )
    arg.add_argument("--interpreter", default=str(ROOT / ".seed/build/luau"))
    args = arg.parse_args()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        paths = [root / f"case-{index}.luau" for index in range(len(LUAU_CASES))]
        for path, (source, _) in zip(paths, LUAU_CASES, strict=True):
            path.write_text(source)
        ours = dump_batch(paths, args.interpreter, True, resolve=True)
        for path, dump, (source, expected) in zip(paths, ours, LUAU_CASES, strict=True):
            oracle = subprocess.run(
                [str(LUAU_AST), str(path)],
                capture_output=True,
                text=True,
                check=False,
                timeout=15,
            )
            assert oracle.returncode == bool(expected), oracle.stderr
            assert (
                oracle.stderr.count("Type function cannot reference outer local")
                == expected
            )
            assert (
                dump["diagnostics"] == ["type_function_outer_local"] * expected
            ), source
            assert dump["lossless"] and not dump["violations"], source
            assert sum(ref[-1] for ref in dump["references"]) == expected, source
            if not expected:
                root_ast = luau_tree(path)["root"]
                assert isinstance(root_ast, dict)
                compare_lexical_references(dump, root_ast, path.read_bytes())
        lua = root / "scopes.lua"
        lua.write_text(LUA51_CLOSURE)
        dump = dump_batch([lua], args.interpreter, True, "lua51", resolve=True)[0]
        assert dump["lossless"] and not dump["diagnostics"] and not dump["violations"]
        disassembly = subprocess.run(
            ["luac5.1", "-p", "-l", "-l", str(lua)],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        ).stdout
        upvalues = [
            [m.group(1) for m in re.finditer(r"^\s+\d+\t(\w+)\s*$", section, re.M)]
            for section in re.split(
                r"^upvalues \(\d+\) for [^\n]+:\n", disassembly, flags=re.M
            )[1:]
        ]
        assert dump["upvalues"] == upvalues == [[], ["x"], ["x", "p"]]
        globals_ = re.findall(r"GETGLOBAL\s+\d+ -\d+\s+; (\w+)", disassembly)
        assert [ref[0] for ref in dump["references"] if ref[2] == "global"] == globals_
        print(
            f"{len(LUAU_CASES)} pinned Luau scope cases and Lua 5.1 globals and forwarded upvalues agree"
        )


if __name__ == "__main__":
    main()

"""Differential test of front/lexer.luau and front/source.luau.

Generates inputs, runs the Luau modules over all of them in one script, and
compares every token and every line/column position with an independent
Python model. usage: differential.py LUAU [SEED] [COUNT]
"""

from __future__ import annotations

import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

KEYWORDS = set(
    "and break do else elseif end false for function if in local nil not or "
    "repeat return then true until while".split()
)
COMPOUND = ("... //= ..= .. == ~= <= >= // :: += -= *= /= %= ^= ->").split()
SYMBOLS = set("+-*/%^#=<>;:,().{}[]&|~?@")
NUMBER_PATTERN = rb"""(?x)
    (\d+\.?\d*|\.\d+)([eE][+-]?\d+)?
  | 0[xX][0-9a-fA-F]+
  | 0[bB][01]+"""
VALID_NUMBER = re.compile(NUMBER_PATTERN)
LEGACY_HEX_NUMBER = re.compile(rb"0[xX][0-9a-fA-F]+[pP]\d+")
NUMBER_SCAN = {
    "luau": re.compile(rb"[0-9._]+(?:[eE][+-]?)?[A-Za-z0-9_]*"),
    "lua51": re.compile(rb"[0-9.]+(?:[eE][+-]?)?[A-Za-z0-9_]*"),
}


def long_level(s: bytes, i: int) -> tuple[int | None, int]:
    """Level of a long bracket whose first '[' is at i, or None."""
    j = i + 1
    while j < len(s) and s[j] == 61:
        j += 1
    return (j - i - 1, j) if j < len(s) and s[j] == 91 else (None, j)


def number_end(s: bytes, i: int, dialect: str) -> tuple[int, str | None]:
    match = NUMBER_SCAN[dialect].match(s, i)
    assert match is not None
    j = match.end()
    text = s[i:j].replace(b"_", b"")
    valid = VALID_NUMBER.fullmatch(text) is not None or (
        dialect == "lua51" and LEGACY_HEX_NUMBER.fullmatch(text) is not None
    )
    return j, None if valid else "malformed_number"


WS = set(b" \t\n\v\f\r")


def ident_start(b: int) -> bool:
    return b == 95 or 65 <= b <= 90 or 97 <= b <= 122


def ident(b: int) -> bool:
    return ident_start(b) or 48 <= b <= 57


Token = tuple[str, int, int, str | None]


def interpolation_text(s: bytes, start: int, following_hole: bool) -> Token:
    normal_end = "interp_end" if following_hole else "interp_simple"
    new_hole = "interp_mid" if following_hole else "interp_begin"
    cursor = start + 1
    while cursor < len(s):
        if s[cursor] in b"\x00\r\n":
            return normal_end, start, cursor, "unterminated_interpolation"
        if s[cursor] == ord("`"):
            return normal_end, start, cursor + 1, None
        if s[cursor] == ord("{"):
            doubled = s.startswith(b"{{", cursor)
            return (
                new_hole,
                start,
                cursor + (2 if doubled else 1),
                "invalid_interpolation_brace" if doubled else None,
            )
        if s[cursor] != ord("\\"):
            cursor += 1
        elif s.startswith(b"\\u{", cursor):
            cursor += 3
        elif s.startswith(b"\\z", cursor):
            cursor += 2
            while cursor < len(s) and s[cursor] in WS:
                cursor += 1
        elif s[cursor + 1 : cursor + 3] == b"\r\n":
            cursor += 3
        else:
            cursor = min(cursor + 2, len(s))
    return normal_end, start, cursor, "unterminated_interpolation"


def tokens(s: bytes, dialect: str = "luau") -> list[Token]:
    out: list[Token] = []
    i, n = 0, len(s)
    braces: list[bool] = []
    while i < n:
        b = s[i]
        if i == 0 and (dialect == "lua51" and b == 35 or n > 2 and s.startswith(b"#!")):
            j = s.find(b"\n", 1)
            out.append(("shebang", 0, n if j < 0 else j, None))
        elif b in WS:
            j = i
            while j < n and s[j] in WS:
                j += 1
            out.append(("whitespace", i, j, None))
        elif s.startswith(b"--", i):
            k = i + 2
            if k < n and s[k] == 91:
                m = k + 1
                while m < n and s[m] == 61:
                    m += 1
                if m < n and s[m] == 91:
                    level = m - k - 1
                    close = b"]" + b"=" * level + b"]"
                    e = s.find(close, m + 1)
                    stop = n if e < 0 else e
                    diag = "unterminated_long_comment" if e < 0 else None
                    if dialect == "lua51" and level == 0 and b"[[" in s[m + 1 : stop]:
                        diag = "nested_long_bracket"
                    nul = s.find(b"\x00", m + 1, stop) if dialect != "lua51" else -1
                    limit = n if e < 0 else e + len(close)
                    if nul >= 0:
                        limit, diag = nul, "unterminated_long_comment"
                    out.append(("long_comment", i, limit, diag))
                    i = out[-1][2]
                    continue
            j = k
            while j < n and s[j] not in (10, 13):
                j += 1
            out.append(("line_comment", i, j, None))
        elif ident_start(b):
            j = i
            while j < n and ident(s[j]):
                j += 1
            out.append(
                ("keyword" if s[i:j].decode() in KEYWORDS else "identifier", i, j, None)
            )
        elif 48 <= b <= 57 or b == 46 and i + 1 < n and 48 <= s[i + 1] <= 57:
            j, diag = number_end(s, i, dialect)
            out.append(("number", i, j, diag))
        elif b == 91 and long_level(s, i)[0] is not None:
            string_level, second = long_level(s, i)
            assert string_level is not None
            close = b"]" + b"=" * string_level + b"]"
            e = s.find(close, second + 1)
            stop = n if e < 0 else e
            diag = "unterminated_long_string" if e < 0 else None
            if (
                dialect == "lua51"
                and string_level == 0
                and b"[[" in s[second + 1 : stop]
            ):
                diag = "nested_long_bracket"
            nul = s.find(b"\x00", second + 1, stop) if dialect != "lua51" else -1
            limit = n if e < 0 else e + len(close)
            if nul >= 0:
                limit, diag = nul, "unterminated_long_string"
            out.append(("long_string", i, limit, diag))
        elif b in (34, 39):
            j, diag = i + 1, "unterminated_string"
            while j < n:
                c = s[j]
                if c == b:
                    j, diag = j + 1, None
                    break
                if c in (10, 13) or (c == 0 and dialect != "lua51"):
                    break
                if c == 92:
                    pair = s[j + 1 : j + 3]
                    j = min(j + 2, n)
                    if pair == b"\r\n" or (dialect == "lua51" and pair == b"\n\r"):
                        j += 1
                    elif pair[:1] == b"z":
                        while j < n and s[j] in WS:
                            j += 1
                else:
                    j += 1
            out.append(("string", i, j, diag))
        elif b == ord("`") or (b == ord("}") and braces and braces[-1]):
            following_hole = b != ord("`")
            if following_hole:
                braces.pop()
            piece = interpolation_text(s, i, following_hole)
            out.append(piece)
            if piece[0] in {"interp_begin", "interp_mid"}:
                braces.append(True)
        else:
            if braces:
                if b == ord("{"):
                    braces.append(False)
                elif b == ord("}"):
                    braces.pop()
            width = 1
            for size in (3, 2):
                if (
                    len(s[i : i + size]) == size
                    and s[i : i + size].decode("latin-1") in COMPOUND
                ):
                    width = size
                    break
            if b == 91 and width == 1 and i + 1 < n and s[i + 1] == 61:
                out.append(("symbol", i, i + 1, "invalid_long_bracket"))
            else:
                kind = "symbol" if width > 1 or chr(b) in SYMBOLS else "unrecognized"
                out.append(
                    (
                        kind,
                        i,
                        i + width,
                        None if kind == "symbol" else "unrecognized_byte",
                    )
                )
        i = out[-1][2]
    out.append(("eof", n, n, "unterminated_interpolation" if braces else None))
    return out


def positions(s: bytes) -> list[tuple[int, int]]:
    starts, i = [0], 0
    while i < len(s):
        c = s[i]
        i += 1
        if c in (10, 13):
            if i < len(s) and s[i] in (10, 13) and s[i] != c:
                i += 1
            starts.append(i)
    res = []
    for off in range(len(s) + 1):
        line = max(k for k, st in enumerate(starts) if st <= off)
        res.append((line + 1, off - starts[line] + 1))
    return res


PIECES = [
    b"[[",
    b"[==[",
    b"[=",
    b"0x",
    b"0b",
    b"1e",
    b"e+",
    b"p-",
    b".5",
    b"_",
    b"1_0",
    b"\\z",
    b"//",
    b"//=",
    b"::",
    b"<<",
    b">>",
    b"&",
    b"|",
    b"?",
    b"@",
    b"->",
    b"..=",
    b"+=",
    b"3.25",
    b"0x1.8p3",
    b"0x1p4",
    b"#!/usr/bin/env luau",
    b"\\x",
    b"\\xG0",
    b"\\u{}",
    b"\\u{110000}",
    b"\\256",
    b"`",
    b"--",
    b"--[[",
    b"]]",
    b"--[==[",
    b"]==]",
    b"[",
    b"=",
    b"]",
    b"'",
    b'"',
    b"\\",
    b"\r\n",
    b"\n\r",
    b"\n",
    b"\r",
    b" ",
    b"\t",
    b"...",
    b"..",
    b".",
    b"~=",
    b"~",
    b"<=",
    b"==",
    b"local",
    b"x_1",
    b"end",
    b"42",
    b"\x00",
    b"\xff",
    b"\\\r\n",
    b"\\\n\r",
    b'\\"',
    b"--[=",
    b"--[==x",
    b"]=]",
    b"a",
    b"_",
    b"9z",
]


def gen(rng: random.Random) -> bytes:
    if rng.random() < 0.3:
        return bytes(rng.randrange(256) for _ in range(rng.randint(0, 40)))
    if rng.random() < 0.4:
        hole = rng.choice((b"1", b'f("`")', b"({ a = {1} }).a", b"`n{1}m`"))
        variant = rng.choice((b"`x{" + hole + b"}y{2}z`", b"`x{" + hole, b"`x{{1}y`"))
        return b"return " + variant
    return b"".join(rng.choice(PIECES) for _ in range(rng.randint(0, 25)))


def luau_literal(b: bytes) -> str:
    return '"' + "".join(f"\\{c}" for c in b) + '"'


ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    root, luau = ROOT, sys.argv[1]
    if "/" in luau:
        luau = str(Path(luau).resolve())
    seed = int(sys.argv[2]) if len(sys.argv) > 2 else 20261205
    count = int(sys.argv[3]) if len(sys.argv) > 3 else 3000
    rng = random.Random(seed)
    cases = [gen(rng) for _ in range(count)]
    lines = [
        "local Source, tokens",
        'if _VERSION == "Luau" then',
        '    Source = require("../../front/source")',
        '    tokens = require("../../front/lexer")',
        "else",
        '    Source = dofile("front/source.luau")',
        '    tokens = dofile("front/lexer.luau")',
        "end",
        "local cases = {",
    ]
    lines += [f"  {luau_literal(c)}," for c in cases]
    lines += [
        "}",
        "for i, bytes in ipairs(cases) do",
        "  local s = Source.new(bytes)",
        "  for _, dialect in ipairs({'luau', 'lua51'}) do",
        "  local nt = tokens(s, dialect)",
        "  local out = {}",
        "  while true do",
        "    local t = nt()",
        "    if not t then break end",
        "    out[#out+1] = t.kind .. ':' .. t.first .. ':' .. t.limit .. ':' .. tostring(t.diagnostic)",
        "  end",
        "  local pos = {}",
        "  for off = 0, #bytes do",
        "    local l, c = s:position(off)",
        "    pos[#pos+1] = l .. ',' .. c",
        "  end",
        "  print(i .. '|' .. dialect .. '|' .. table.concat(out, ' ') .. '|' .. table.concat(pos, ' '))",
        "  end",
        "end",
    ]
    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=root / "tests" / "front",
        prefix=".differential-",
        suffix=".luau",
        delete=False,
    ) as temp:
        temp.write("\n".join(lines))
        script = Path(temp.name)
    try:
        run = subprocess.run(
            [luau, str(script)], cwd=root, capture_output=True, text=True, timeout=600
        )
    finally:
        script.unlink()
    got = run.stdout.splitlines()
    assert run.returncode == 0 and len(got) == count * 2, (
        run.returncode,
        run.stderr[-2000:],
    )
    bad = 0
    for line in got:
        index, dialect, toks, pos = line.split("|")
        case = cases[int(index) - 1]
        want_toks = " ".join(
            f"{k}:{a}:{b}:{d if d else 'nil'}" for k, a, b, d in tokens(case, dialect)
        )
        want_pos = " ".join(f"{l},{c}" for l, c in positions(case))
        if toks != want_toks or pos != want_pos:
            bad += 1
            if bad <= 5:
                print(
                    f"MISMATCH case {index} ({dialect}): {case!r}\n  luau tokens {toks}\n  want tokens {want_toks}"
                    f"\n  luau pos {pos}\n  want pos {want_pos}"
                )
    if bad:
        raise SystemExit(
            f"seed={seed}: {bad} of {count * 2} dialect-input pairs differ from the model"
        )
    print(
        f"lexer and positions match the model on {count} inputs in both dialects (seed {seed})"
    )


if __name__ == "__main__":
    main()

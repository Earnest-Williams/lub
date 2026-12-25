from collections.abc import Callable
import operator
import re
import resource
from pathlib import Path
from random import Random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
import p2_module
from p2_ir import parse, render


def run(command, data=b'', status=0):
    result = subprocess.run(command, input=data, capture_output=True, timeout=20, cwd=ROOT)
    if result.returncode != status:
        raise AssertionError((command, result.returncode, result.stderr[-800:], data[:400]))
    return result.stdout, result.stderr


def check(compiler, image, source, status=0, expected=b'', trap=None, *, stderr=b''):
    data = source.replace(b'--!lub\n', b'--!lub\n--!dump\n', 1)
    first, dump = run([compiler], data)
    assert first.startswith(b'\x7fELF') and (first, dump) == run([compiler], data)
    assert render(parse(dump.decode())).encode() == dump
    image.write_bytes(first)
    image.chmod(0o700)
    out, err = run([image], status=status)
    assert out == expected
    if trap:
        assert trap in err, err
    else:
        assert err == stderr, err
    return dump.decode()


def module_case(compiler, source, target='linux', profile='scalar'):
    original = p2_module.emit(compiler, source)
    text = original.print()
    assert text.startswith(f'module x86_64-{target} profile {profile}\n')
    restored = p2_module.read(text)
    assert restored.print() == text and render(restored.ir) == render(original.ir)
    return text


def reject_module(text):
    try:
        p2_module.read(text)
    except (ValueError, KeyError, IndexError):
        return
    raise AssertionError(text[:300])


def effect_cases(compiler, image):
    source = b'''--!lub
systems static bytes: [1]u8 = {0}
systems function left(n: i32)
    if n == 0 then sys_read(0, bytes:view()) return end
    right(n-1)
end
systems function right(n: i32)
    if n == 0 then sys_write(1, "x") return end
    left(n-1)
end
systems function stop()
    left(1)
    sys_exit(1)
end
systems function main(): i32
    left(1)
    return 0
end
'''
    check(compiler, image, source, expected=b'x')
    text = module_case(compiler, source)
    for name in ('left', 'right', 'main'):
        assert re.search(rf'^func {name} .* effects=\{{read,write\}}$', text, re.M)
    assert re.search(r'^func stop .* effects=\{unknown\}$', text, re.M)
    for tag, effect in [('sys_read', 'read'), ('sys_write', 'write'), ('sys_exit', 'unknown')]:
        assert f'signature={tag} effects={{{effect}}}' in text
    for pattern, old, new in [
            ('func main ', 'effects={read,write}', 'effects={read}'),
            (' call void ', 'effects={read,write}', 'effects={write}'),
            (' call void ', 'abi=sysv', 'abi=lub'),
            ('signature=sys_exit', '{unknown}', '{}'),
            ('signature=sys_read', 'sys_read', 'sys_write'),
            ('func left ', ' abi=sysv', '')]:
        row = next(line for line in text.splitlines() if pattern in line)
        assert old in row
        reject_module(text.replace(row, row.replace(old, new)))
    chain = ''.join(f'systems function relay{i}() relay{i+1}() end\n' for i in range(129))
    chain += 'systems function relay129() sys_write(1, "ok") end\nsystems function main(): i32 relay0() return 0 end\n'
    wide = module_case(compiler, b'--!lub\n'+chain.encode())
    assert len(re.findall(r'^func .* effects=\{write\}$', wide, re.M)) == 131
    for stem, op in [('callbacks', 'call.indirect'), ('places', 'call.value')]:
        module = module_case(compiler, (ROOT / f'tests/p2/{stem}.lub').read_bytes())
        for pattern in ('callback ', f' {op} ', ' func.addr '):
            line = next(row for row in module.splitlines() if pattern in row)
            effects = 'effects={}' if pattern == ' func.addr ' else 'effects={unknown}'
            assert ' abi=sysv signature=callback.' in line and f' {effects}' in line
            for old, new in [('abi=sysv', 'abi=lub'), ('signature=callback.', 'signature=callback.9'),
                             (effects, 'effects={read}')]:
                reject_module(module.replace(line, line.replace(old, new)))
    callback = b'''--!lub
systems function write(n: i32): i32 sys_write(1, "x") return n end
systems function wrap(n: i32): i32 return write(n) end
systems function apply(f: fn(i32): i32): i32 return f(1) end
systems function main(): i32 return apply(wrap) end
'''
    check(compiler, image, callback, 1, b'x')
    module = module_case(compiler, callback)
    assert re.search(r'^func wrap .* effects=\{write\}$', module, re.M)
    for name in ('apply', 'main'):
        row = next(r for r in module.splitlines() if r.startswith(f'func {name} '))
        assert row.endswith('effects={unknown}')
        reject_module(module.replace(row, row.replace('{unknown}', '{}')))


def declaration_cases(compiler):
    source = br'''--!lub
systems static total: i32 = 7
systems function main(): i32
    local a = "A\x00\xff"
    local b = ""
    local p = &total
    total = p.* + 1
    sys_write(1, "hi")
    return total
end
'''
    text = module_case(compiler, source)
    assert re.search(r'^literal \d+ 3 -$', text, re.M)
    for old, new in [('global 0 total 1 0 0', 'global 0 total 2 0 0'),
                     ('init 0 1 7', 'init 0 1 2147483648'),
                     ('init 0 1 7', 'init 0 1 7\ninit 0 1 7'),
                     ('static.load i32 0', 'static.load i32 1'),
                     ('static.store 0', 'static.store 1'),
                     ('4100ff', '4100f'), (' 3 6869', ' 4 6869'),
                     ('string const.bytes 0 3', 'string const.bytes 1 2')]:
        assert old in text
        reject_module(text.replace(old, new, 1))
    address = re.search(r'static.addr data\.\d+ 0 ', text)
    assert address
    reject_module(text.replace(address[0], address[0][:-2]+'99 ', 1))
    long_string = b'--!lub\nsystems function main(): i32 local s = "' + b'x'*2049 + b'" return 0 end\n'
    assert '78'*2049 in module_case(compiler, long_string)
    records = module_case(compiler, (ROOT / 'tests/forms/records.lub').read_bytes())
    for old, new in [('Point x y', 'Point x x'), ('init 32 4 200', 'init 32 3 1'),
                     ('init 38 12 65535', 'init 40 12 65535'),
                     ('init 185 14 -1', 'init 186 14 -1'),
                     ('errors 0 Late Soon Never', 'errors 0 Late Soon')]:
        assert old in records
        reject_module(records.replace(old, new, 1))
    missing = re.sub(r'^init 48 .*\n', '', records, flags=re.M)
    assert missing != records
    reject_module(missing)
    floats = module_case(compiler, b'--!lub\nsystems function main(): i32 local x: f32 = -0.0 local y: f64 = -0.0 return 0 end\n')
    for bits in ('0x80000000', '0x8000000000000000'):
        assert f' {bits} ' in floats
        reject_module(floats.replace(f' {bits} ', ' 0x80 ', 1))


def check_removal(seed, compiler, image):
    root = ROOT / 'bootstrap/lub1'
    units = (root / 'manifest').read_text().splitlines()
    sources = [(root / ('linux.lub' if u == '@platform' else u)).read_bytes() for u in units]
    fast = sources[units.index('fast.lub')]
    start = fast.index(b'\n', fast.index(b'systems function fast_proven('))
    stop = fast.index(b'\nend\n', start)
    sources[units.index('fast.lub')] = fast[:start] + b'\n    return false' + fast[stop:]
    baseline = image.with_name('retain')
    baseline.write_bytes(run([seed], b''.join(sources))[0])
    baseline.chmod(0o700)

    def compare(source, count, status=0, trap_at=None, trap=b'index out of bounds'):
        module = p2_module.emit(compiler, source)
        text = module.print()
        assert text.count('check-log ') == count
        outputs = []
        code = []
        for build in (baseline, compiler):
            binary, err = run([build], source)
            assert not err
            if build == compiler:
                p2_module.verify_checks(binary, module.ir, 0)
            else:
                assert not p2_module.debug_checks(binary)
            image.write_bytes(binary)
            image.chmod(0o700)
            outputs.append(run([image], status=status))
            raw = image.with_suffix('.text')
            run(['objcopy', '-O', 'binary', '--only-section=.text', image, raw])
            code.append(raw.read_bytes())
        assert outputs[0] == outputs[1]
        branch = bytes.fromhex('48 39 d1 0f 82')
        assert code[0].count(branch) - code[1].count(branch) == count
        if status:
            site = source.rindex(b'[') if trap_at is None else trap_at
            assert outputs[1] == (b'', b'lub1: %s at byte %d\n' % (trap, site))
        if not count:
            assert code[0] == code[1]
        return text

    source = b'''--!lub
systems static a: [4]i32 = {10, 20, 30, 40}
systems static hits: i32 = 0
systems function next(): i32
    hits = hits+1
    return -1
end
systems function main(): i32
    a[0] = a[next() & 3]
    local b: [2]i32 = {1, 2}
    b[1] = a[3]
    return a[0]+b[1]+hits-81
end
'''
    text = compare(source, 6)
    row = 'check-log index.chk span 9:12-9:25 pass fixed-index-v1 reason mask 3 < extent 4'
    assert row in text
    for replacement in ('', row+'\n'+row, row.replace('mask', 'constant'), row.replace('3 <', '2 <'),
                        row.replace('extent 4', 'extent 5'), row.replace('9:25', '9:24')):
        reject_module(text.replace(row+'\n', replacement+'\n' if replacement else ''))
    command = [sys.executable, '-B', ROOT / 'tools/p2_module.py', '--check-elf', image]
    assert run(command, text.encode()) == (text.encode(), b'')
    damaged = bytearray(image.read_bytes())
    tag = b'fixed-index-v1\0'
    damaged[damaged.index(tag)+len(tag)+16] ^= 1
    image.write_bytes(damaged)
    assert b'native check log' in run(command, text.encode(), status=1)[1]

    prefix = b'--!lub\nsystems static a: [4]i32 = {..zero}\nsystems function main(): i32\n'
    for statement in (b'return a[-1]', b'return a[4]', b'local i: i32 = -1 return a[i & 4]',
                      b'local i: i32 = 4 return a[i]', b'local v = a:sub(0, 0) return v[0]',
                      b'a[4] = 1+2147483647 return 0'):
        compare(prefix+statement+b'\nend\n', 0, 134)
    compare(prefix+b'local v = a:view() return v[0]\nend\n', 0)
    compare(prefix+b'local i: i32 = 1 return a[i & 7]\nend\n', 0)
    compare(prefix+b'local i: i32 = 2 a[i & 3] = 0 return a[i]\nend\n', 1)
    places = compare((ROOT / 'tests/p2/places.lub').read_bytes(), 4)
    assert 'check-log ptr.index.chk ' in places and 'check-log array.index.chk ' in places
    print('P2 fixed-index check logs, machine-code removals, retained traps and forged records passed')

    loop = (ROOT / 'tests/p2/ranges.lub').read_bytes()
    text = compare(loop, 6)
    assert text.count('pass bounds-v2 reason prior') == 2
    assert 'cmp.lt ' in text
    reject_module(text.replace('cmp.lt ', 'cmp.le ', 1))
    assert text.count('pass bounds-v2 reason guard 6:11-6:17') == 3
    assert 'check-log index.addr span 8:9-8:13' in text
    reject_module(text.replace('guard 6:11', 'guard 6:12', 1))
    reject_module(text.replace('reason guard', 'reason prior', 1))
    tag = b'bounds-v2\0'
    damaged = bytearray(image.read_bytes())
    damaged[damaged.index(tag)+len(tag)+16] ^= 1
    image.write_bytes(damaged)
    assert b'native check log' in run(command, text.encode(), status=1)[1]

    def dynamic(body, count=0, status=0):
        return compare(prefix+b'local v = a:view() local i: usize = 0\n'+body+b'\nend\n', count, status)

    text = dynamic(b'v[i] = v[i]+1 return v[i]-1', 2)
    assert text.count('pass bounds-v2 reason prior 5:1-5:5') == 2
    reject_module(text.replace('prior 5:1-5:5', 'prior 5:8-5:12', 1))
    dynamic(b'return v[i]+v[i]', 1)
    first = prefix+b'local v = a:view() local i: usize = 4 return v[i]+v[i]\nend\n'
    compare(first, 1, 134, first.index(b'[i]'))
    dynamic(b'return v[0]+v[0]', 1)
    dynamic(b'while i < 4 do a[i] = 0 i = i+1 end return 0', 1)
    dynamic(b'while i < 5 do a[i] = 0 i = i+1 end return 0', 0, 134)
    dynamic(b'while i < #v do i = 4 return v[i] end return 0', 0, 134)
    dynamic(b'while i < #v do v = v:sub(0, 0) return v[i] end return 0', 0, 134)
    dynamic(b'local x = v[i] i = 4 return x+v[i]', 0, 134)
    dynamic(b'local x = v[i] v = v:sub(0, 0) return x+v[i]', 0, 134)
    dynamic(b'local p = &i local x = v[i] p.* = 4 return x+v[i]', 0, 134)
    dynamic(b'local w = a:sub(0, 0) if i < #v then return w[i] end return 0', 0, 134)
    dynamic(b'i = 4 if i < #v then v[i] = 0 end return v[i]', 1, 134)
    dynamic(b'i = 4 local x = false and v[i] == 0 return v[i]', 0, 134)
    dynamic(b'i = 4 if i <= #v then return v[i] end return 0', 0, 134)
    dynamic(b'while i < #v do i = i+1 end return v[i]', 0, 134)
    dynamic(b'local x = v[i] if i == 0 then i = 4 end return x+v[i]', 0, 134)
    dynamic(b'local j: i32 = -1 if j < 4 then return a[j] end return 0', 0, 134)
    print('P2 guard and prior-access proofs, invalidation and trap sites passed')

    source = (ROOT / 'tests/p2/induction.lub').read_bytes()
    text = compare(source, 7)
    assert 'reason join 6:22-6:42' in text
    assert text.count('reason induction [1,7]') == 5
    assert 'reason induction [0,6]' in text
    for old, new in [('join 6:22-6:42', 'join 6:22-6:26'), ('[1,7]', '[1,6]'),
                     ('cmp.gt ', 'cmp.lt '), ('const i32 7 ', 'const i32 8 ')]:
        assert old in text
        reject_module(text.replace(old, new, 1))
    damaged = bytearray(image.read_bytes())
    tag = b'bounds-v3\0'
    damaged[damaged.index(tag)+len(tag)+24+20] ^= 1
    image.write_bytes(damaged)
    assert b'native check log' in run(command, text.encode(), status=1)[1]

    dynamic(b'if i == 0 then v[i] = 1 else v[i] = 2 end return v[i]-1', 1)
    dynamic(b'i = 4 if i == 0 then v[i] = 1 end return v[i]', 0, 134)
    dynamic(b'if i == 0 then v[i] = 1 i = 4 else v[i] = 2 end return v[i]', 0, 134)
    dynamic(b'if i == 0 then v[i] = 1 v = v:sub(0, 0) else v[i] = 2 end return v[i]', 0, 134)
    dynamic(b'i = 4 if i == 0 then v[i] = 1 else v[0] = 2 end return v[i]', 0, 134)
    dynamic(b'i = 4 if i == 0 then v[i] = 1 else a[i-1] = 2 end return v[i]', 0, 134)
    dynamic(b'local j: i32 = 3 while j >= 0 do a[j] = 1 j = j-1 end return 0', 1)
    dynamic(b'local j: i32 = -1 while j < 3 do a[j+1] = 1 j = j+1 end return 0', 1)
    dynamic(b'local j: i32 = 4 while j < 3 do a[j] = 1 j = j+1 end return 0')
    dynamic(b'local j: i32 = 0 while j < 4 do a[j+1] = 1 j = j+1 end return 0', 0, 134)
    dynamic(b'local j: i32 = 0 while j < 4 do a[j] = 1 j = j-1 end return 0', 0, 134)
    dynamic(b'local j: i32 = 0 while j < 4 do j = j+1 a[j] = 1 end return 0', 0, 134)
    dynamic(b'local j: i32 = 0 while j < 4 do if j == 0 then j = 4 end a[j] = 1 j = j+1 end return 0', 0, 134)
    dynamic(b'local j: i32 = 0 local p = &j while j < 4 do p.* = 4 a[j] = 1 j = j+1 end return 0', 0, 134)
    overflow = (prefix+b'local j: i32 = 2147483646 while j <= 2147483646 do '
                b'a[j-2147483646] = 1 j = j+2 end return 0\nend\n')
    compare(overflow, 1, 134, overflow.index(b'+'), b"i32 overflow '+'")
    print('P2 all-path joins, induction ranges, affine indices and invalidations passed')

    source = (ROOT / 'tests/p2/multi_bounds.lub').read_bytes()
    text = compare(source, 4)
    assert text.count('reason induction [0,11]') == 2
    assert text.count('reason join ') == 2
    for old, new in [('cmp.le ', 'cmp.ge '), ('cmp.ge ', 'cmp.le '),
                     ('induction [0,11]', 'induction [0,10]'), ('join 32:26', 'join 32:27')]:
        assert old in text
        reject_module(text.replace(old, new, 1))

    dynamic(b'local j: usize = 1 local x = v[i]+v[j] i = 4 return x+v[j]+v[i]', 1, 134)
    dynamic(b'local w = a:view() local x = v[i]+w[i] v = v:sub(0, 0) return x+w[i]+v[i]', 1, 134)
    dynamic(b'local w = a:view() if i < #v then if i < #w then return v[i]+w[i] end end return 1', 2)
    dynamic(b'local j: i32 = 0 while j < 2 do local k: i32 = 0 while k < 2 do '
            b'j = 4 a[j*2+k] = 1 k = k+1 end j = j+1 end return 0', 0, 134)
    dynamic(b'local j: i32 = 0 while j < 2 do local k: i32 = 0 while k < 3 do '
            b'a[j*2+k] = 1 k = k+1 end j = j+1 end return 0', 0, 134)
    dynamic(b'local step: usize = 2 while i <= 3 do a[i] = 1 i = i+step end return 0', 1)
    dynamic(b'local step: i32 = -1 local j: i32 = 0 while j < 4 do a[j] = 1 j = j+step end return 0', 0, 134)
    dynamic(b'local step: i32 = 1 if step <= 0 then return 1 end local j: i32 = 0 '
            b'while j < 4 do a[j] = 1 step = -1 j = j+step end return 0', 0, 134)
    dynamic(b'local step: i32 = 1 local p = &step if step <= 0 then return 1 end local j: i32 = 0 '
            b'while j < 4 do a[j] = 1 p.* = -1 j = j+step end return 0', 0, 134)
    indices = b''.join(b'local k%d: usize = 0 ' % n for n in range(17))
    reads = b'+'.join(b'v[k%d]' % n for n in range(17))
    dynamic(indices+b'return '+reads+b'+v[k0]+v[k16]', 1)
    print('P2 nested indices, symbolic strides, concurrent proofs and capacity fallback passed')

    source = (ROOT / 'tests/p2/pitch.lub').read_bytes()
    text = compare(source, 3)
    assert 'reason induction [0,23]' in text
    assert 'reason guard 5:8-5:23' in text and 'reason guard 37:11-37:19' in text
    for old, new in [('cmp.lt ', 'cmp.le '), ('induction [0,23]', 'induction [0,22]'),
                     ('guard 5:8-5:23', 'guard 5:8-5:22'), ('mul.chk ', 'mul.wrap ')]:
        assert old in text
        reject_module(text.replace(old, new, 1))

    dynamic(b'local j: i32 = 0 while j <= 3 do a[j+1] = 1 '
            b'if i == 0 then j = j+2 else j = j+4 end end return 0', 1)
    dynamic(b'local j: i32 = 3 while j >= 0 do a[j-1] = 1 j = j-2 j = j-4 end return 0', 1)
    dynamic(b'local j: i32 = 0 while j <= 3 do a[j+1] = 1 '
            b'if i == 0 then j = j+3 else j = j+2 end end return 0', 0, 134)
    dynamic(b'local j: i32 = 0 while j < 4 do a[j] = 1 j = j+1 j = j-2 end return 0', 0, 134)
    dynamic(b'local j: i32 = 0 while j < 4 do a[j] = 1 j = j+1 j = 5 end return 0', 0)
    dynamic(b'local start: i32 = 0 local stop: i32 = 5 if start < 0 or stop > 5 then return 1 end '
            b'local j = start while j < stop-1 do a[j] = 1 j = j+1 end return 0', 1)
    dynamic(b'local last: usize = 4 if last > #v then return 1 end '
            b'while i < last do v = v:sub(0, 0) return v[i] end return 1', 0, 134)
    dynamic(b'local last: usize = 4 if last > #v then return 1 end last = 5 '
            b'while i < last do v[i] = 1 i = i+1 end return 0', 0, 134)
    grid = (b'local h: usize = 2 local w: usize = 2 local j: usize = 1 i = 1 '
            b'if h*w > #v then return 1 end ')
    dynamic(grid+b'if i < h and j < w then return v[i*w+j] end return 1', 1)
    for change in (b'w = 4 ', b'h = 3 i = 2 ', b'v = v:sub(0, 1) '):
        dynamic(grid+change+b'if i < h and j < w then return v[i*w+j] end return 1', 0, 134)
    dynamic(grid+b'if i < h and j < w then j = 2 return v[i*w+j] end return 1', 0, 134)
    overflow = (prefix+b'local v = a:view() local i: usize = 0 '+
                grid.replace(b'h: usize = 2', b'h: usize = 18446744073709551615')+
                b'if i < h and j < w then return v[i*w+j] end return 1\nend\n')
    compare(overflow, 1, 134, overflow.index(b'*'), b"usize overflow '*'")
    print('P2 runtime pitch, symbolic endpoints and multiple updates passed')

    source = (ROOT / 'tests/p2/recurrence.lub').read_bytes()
    text = compare(source, 2)
    assert text.count('endblock back ') == 5 and text.count('endblock poll ') == 8
    assert 'induction [2,15]' in text and 'induction [1,15]' in text
    for old, new in [('mul.chk ', 'mul.wrap '), ('add.chk i32 24 ', 'sub.chk i32 24 '),
                     ('quot.chk ', 'mul.chk '), ('induction [2,15]', 'induction [2,14]'),
                     ('endblock poll ', 'endblock br ')]:
        assert old in text
        reject_module(text.replace(old, new, 1))
    unpolled = compare(source.replace(b'systems function', b'@nopoll systems function'), 2)
    assert unpolled.count('endblock back ') == 5 and 'endblock poll ' not in unpolled

    dynamic(b'local j: i32 = 0 while j < 4 do a[j] = 1 j = j*j+1 end return 0', 1)
    dynamic(b'local j: i32 = 1 while j < 4 do a[j] = 1 j = j+j*j end return 0', 1)
    dynamic(b'local j: i32 = 1 while j < 4 do a[j] = 1 '
            b'if i == 0 then i = 1 j = j*j else j = j*2 end end return 0', 1)
    dynamic(b'local j: i32 = 2 while j < 4 do a[j] = 1 '
            b'if i == 0 then j = j*j else j = j-3 end end return 0')
    dynamic(b'local j: i32 = 1 while j < 4 do j = j*j+3 a[j] = 1 end return 0', 0, 134)
    dynamic(b'local j: i32 = 2 while j < 4 do a[j] = 1 j = j*%j end return 0')
    dynamic(b'local j: i32 = -1 while j < 4 do a[j] = 1 j = j*j+1 end return 0', 0, 134)
    dynamic(b'local j: i32 = 1 while j < 4 do a[j-1] = 1 j = j*j*0 end return 0', 0, 134)
    dynamic(b'local j: i32 = 2 while j < 4 do a[j-2] = 1 j = j//2 end return 0', 0, 134)
    dynamic(b'local j: i32 = 2 while j > 0 do a[j] = 1 j = j*j end return 0', 0, 134)
    for condition in (b'i == 0', b'i ~= 0'):
        unsafe = b'j = j-3'
        safe = b'j = j*j'
        left, right = (unsafe, safe) if condition == b'i == 0' else (safe, unsafe)
        text = dynamic(b'local j: i32 = 2 while j < 4 do a[j] = 1 if '+condition+
                       b' then '+left+b' else '+right+b' end end return 0', 0, 134)
        assert text.count('endblock back ') == 2
    overflow = (prefix+b'local j: i32 = 50000 while j <= 50000 do '
                b'a[j-50000] = 1 j = j*j end return 0\nend\n')
    compare(overflow, 1, 134, overflow.index(b'*'), b"i32 overflow '*'")
    print('P2 polynomial growth, integer division and multiple back edges passed')

    source = (ROOT / 'tests/p2/signed_ranges.lub').read_bytes()
    text = compare(source, 7)
    for interval in ('[0,16]', '[0,9]', '[0,5]', '[1,15]', '[0,3]'):
        assert 'reason induction '+interval in text
    assert text.count('reason induction [0,7]') == 2
    for old, new in [('induction [0,9]', 'induction [0,8]'), ('mul.chk ', 'mul.wrap '),
                     ('quot.chk ', 'fdiv.chk '), ('cmp.lt ', 'cmp.le ')]:
        assert old in text
        reject_module(text.replace(old, new, 1))
    dynamic(b'local j: i32 = 2 while j < 4 do a[j] = 1 j = j*j-1 end return 0', 1)
    dynamic(b'local j: i32 = -1 while j < 2 do a[j+1] = 1 j = j*j*j+3 end return 0', 1)
    dynamic(b'local j: i32 = -1 while j < 2 do a[j+1] = 1 j = j*j-3 end return 0', 0, 134)
    dynamic(b'local j: i32 = 0 while j < 4 do a[j*j-3*j+1] = 1 j = j+1 end return 0', 0, 134)
    dynamic(b'local j: i32 = 2 while j < 4 do a[j-2] = 1 j = j*j j = 5-j end return 0', 0, 134)
    dynamic(b'local d: i32 = 2 local j: i32 = 3 while j > 0 do a[j] = 1 '
            b'j = j//d d = d+1 end return 0')
    dynamic(b'local d: i32 = -1 local j: i32 = 1 while j < 4 do a[j] = 1 '
            b'j = j//d end return 0', 0, 134)
    dynamic(b'local d: i32 = 2 if d < 2 then return 1 end local j: i32 = -3 '
            b'while j < 0 do a[j//d+1] = 1 j = j+1 end return 0', 0, 134)
    dynamic(b'local d: i32 = 2 if d < 2 then return 1 end local j: i32 = -3 '
            b'while j < 0 do a[quot(j, d)+1] = 1 j = j+1 end return 0', 1)
    for expr, op in [(b'j//d', b'//'), (b'quot(j, d)', b'quot')]:
        zero = (prefix+b'local d: i32 = 0 local j: i32 = 3 while j > 0 do a[j] = 1 j = '+
                expr+b' end return 0\nend\n')
        compare(zero, 1, 134, zero.index(op), b"zero divisor '"+op+b"'")
        overflow = (prefix+b'local d: i32 = -1 local j: i32 = 3 while j > 0 do a[j] = 1 '
                    b'local m: i32 = -2147483648 j = '+expr+b' return '+expr.replace(b'j', b'm')+
                    b' end return 0\nend\n')
        compare(overflow, 1, 134, overflow.rindex(op), b"i32 overflow '"+op+b"'")
    dynamic(b'local j: i32 = -10000 while j < 10000 do a[(j-j)*j] = 1 '
            b'j = j+1 break end return 0', 1)
    dynamic(b'local d: i32 = 2 if d < 1 or d > 3 then return 1 end local j: i32 = -1 '
            b'while j < 3 do a[j+1] = 1 j = j*j+d end return 0', 1)
    print('P2 signed polynomial ranges, split intervals and runtime divisors passed')

    source = (ROOT / 'tests/p2/wide_ranges.lub').read_bytes()
    text = compare(source, 5)
    assert text.count('reason induction [0,3]') == 3
    assert 'reason induction [0,0]' in text and 'reason induction [3,3]' in text
    for old, new in [('const i64 4294967300 ', 'const i64 4294967301 '),
                     ('const i64 -4611686018427387903 ', 'const i64 -4611686018427387904 '),
                     ('induction [3,3]', 'induction [0,0]'), ('mul.chk ', 'mul.wrap ')]:
        assert old in text
        reject_module(text.replace(old, new, 1))

    for stop, removed in [(512, 1), (1024, 1), (2048, 0)]:
        dynamic(b'local j: i32 = 0 while j < %d do a[(j//2)*2-j+(1+1-1)] = 1 '
                b'j = j+1 end return 0' % stop, removed)
    dynamic(b'local j: i64 = 4611686018427387900 while j <= 4611686018427387903 do '
            b'a[4611686018427387903-j] = 1 j = j+1 end return 0', 1)
    dynamic(b'local j: i64 = 4611686018427387904 while j <= 4611686018427387904 do '
            b'a[j-4611686018427387904] = 1 j = j+1 end return 0', 1)
    dynamic(b'local j: i64 = -4611686018427387903 while j <= 4611686018427387903 do '
            b'a[j-j] = 1 j = j+4611686018427387903 end return 0', 1)
    dynamic(b'local j: i64 = 4294967296 while j < 4294967301 do '
            b'a[j-4294967296] = 1 j = j+1 end return 0', 0, 134)
    dynamic(b'local j: i64 = 0 while j < 10000 do a[(2*j+3)-(j+2*j)] = 1 '
            b'j = j+1 end return 0', 0, 134)
    dynamic(b'local j: i64 = 0 while j < 10000 do a[(j-1)*(j-1)] = 1 '
            b'j = j+1 end return 0', 0, 134)
    for op, expr in [(b'*', b'j*4'), (b'+', b'j+j+j')]:
        overflow = (prefix+b'local j: i64 = 4611686018427387903 while j > 0 do '
                    b'a['+expr+b'] = 1 j = j-1 end return 0\nend\n')
        compare(overflow, 0, 134, overflow.rindex(op), b"i64 overflow '"+op+b"'")
    print('P2 wide intervals, affine cancellation, sparse refinement and proof limits passed')

    source = (ROOT / 'tests/p2/correlated.lub').read_bytes()
    text = compare(source, 10)
    assert text.count('reason induction [7,7]') == 3
    assert text.count('reason induction [0,0]') == 4
    for old, new in [('induction [7,7]', 'induction [6,7]'), ('const i64 7 ', 'const i64 8 '),
                     ('sub.chk i64 26 ', 'add.chk i64 26 '), ('const u64 -7 ', 'const u64 -5 '),
                     ('add.chk i64 23 ', 'add.wrap i64 23 ')]:
        assert old in text
        reject_module(text.replace(old, new, 1))

    pair = b'local j: i64 = 0 local k: i64 = 3 '
    loop = b'while j < 4 do a[j+k] = 1 '
    dynamic(pair+loop+b'j = j+1 k = k-1 end return 0', 1)
    dynamic(pair+loop+b'j = j+1 if i == 0 then k = k-1 end end return 0')
    dynamic(pair+loop+b'j = j+1 if i ~= 0 then k = k-1 end end return 0', 0, 134)
    dynamic(pair+loop+b'j = j+1 if i ~= 0 then k = k-1 else k = k+1 end end return 0', 0, 134)
    dynamic(pair+loop+b'j = j+2 k = k-1 end return 0', 0, 134)
    dynamic(pair+loop+b'j = j+1 k = k-%1 end return 0')
    dynamic(pair+b'local p = &k '+loop+b'j = j+1 k = k-1 p.* = 3 end return 0', 0, 134)
    dynamic(b'local j: i64 = 0 local k: i64 = 4 while j <= 4 do '
            b'a[j*k] = 1 j = j+1 k = k-1 end return 0', 0, 134)
    dynamic(b'local j: u64 = 18446744073709551612 while j <= 18446744073709551615 do '
            b'a[j-18446744073709551612] = 1 if j == 18446744073709551615 then break end '
            b'j = j+1 end return 0', 1)
    dynamic(b'local j: i64 = 9223372036854775807 while j >= 9223372036854775804 do '
            b'a[9223372036854775807-j] = 1 j = j-1 end return 0', 1)
    for ty, start, expr, op in [(b'i64', b'-9223372036854775808', b'j//(-1)', b'//'),
                                (b'u64', b'18446744073709551615', b'j+1', b'+'),
                                (b'u64', b'9223372036854775808', b'j*2', b'*')]:
        overflow = (prefix+b'local j: '+ty+b' = '+start+b' while j <= '+start+
                    b' do a['+expr+b'] = 1 j = j+1 end return 0\nend\n')
        compare(overflow, 0, 134, overflow.index(op), ty+b" overflow '"+op+b"'")
    print('P2 full-width loop endpoints, correlated counters and skipped updates passed')

    source = (ROOT / 'tests/p2/general64.lub').read_bytes()
    text = compare(source, 6)
    assert text.count('reason induction [0,7]') == 3
    for interval in ('[5,7]', '[2,6]', '[0,6]'):
        assert 'reason induction '+interval in text
    for old, new in [('induction [2,6]', 'induction [2,5]'),
                     ('const i64 -9223372036854775801 ', 'const i64 -9223372036854775800 '),
                     ('const i64 6 ', 'const i64 7 '),
                     ('sub.chk i64 30 ', 'add.chk i64 30 '),
                     ('add.chk i64 39 ', 'add.wrap i64 39 ')]:
        assert old in text
        reject_module(text.replace(old, new, 1))

    top = (b'local first: u64 = 18446744073709551612 local step: u64 = 1 '
           b'if first < 18446744073709551612 then return 1 end local j = first '
           b'while j <= 18446744073709551615 do a[j-18446744073709551612] = 1 ')
    overflow = prefix+top+b'j = j+step end return 0\nend\n'
    compare(overflow, 1, 134, overflow.index(b'+step'), b"u64 overflow '+'")
    underflow = overflow.replace(b'18446744073709551612', b'18446744073709551611', 2)
    compare(underflow, 1, 134, underflow.index(b'-1844'), b"u64 overflow '-'")
    dynamic(top+b'if j == 18446744073709551615 then break end j = j+step end return 0', 1)
    dynamic(b'local j: u64 = 0 while j <= 18446744073709551615 do '
            b'a[j-j] = 1 if j > 0 then break end j = j+18446744073709551615 end return 0', 1)
    dynamic(b'local j: i64 = 0 while j >= -9223372036854775808 do '
            b'a[j-j] = 1 if j < 0 then break end j = j+(-9223372036854775808) end return 0', 1)
    dynamic(b'local first: i64 = 9223372036854775803 local step: i64 = 1 '
            b'if first < 9223372036854775803 or step < 1 then return 1 end '
            b'local j = first while j <= 9223372036854775807 do '
            b'a[j-9223372036854775803] = 1 j = j+step end return 0', 0, 134)
    sync = (b'local first: i64 = 0 local step: i64 = 1 '
            b'if first < 0 or first > 1 or step < 1 or step > 2 then return 1 end '
            b'local j = first local k: i64 = 2 while j < 4 do a[j+k] = 1 ')
    dynamic(sync+b'j = j+step k = k-step end return 0', 1)
    dynamic(sync+b'j = j+step step = 2 k = k-step end return 0')
    dynamic(sync+b'j = j+step k = k+step end return 0', 0, 134)
    dynamic(sync+b'j = j+step if i == 1 then k = k-step end end return 0', 0, 134)
    dynamic(sync.replace(b'local j = first', b'local p = &step local j = first')+
            b'j = j+step k = k-step end return 0')
    dynamic(sync.replace(b'step: i64 = 1', b'step: i64 = 0').replace(b'step < 1', b'step < 0')+
            b'if step == 0 then break end j = j+step k = k-step end return 0', 1)
    dynamic(sync.replace(b'local j = first', b'local other: i64 = 1 local j = first')+
            b'j = j+step k = k-other end return 0')
    print('P2 full-width general intervals, runtime seeds and shared strides passed')


def span_cases(compiler):
    def slices(source):
        module = p2_module.read(module_case(compiler, source))
        result = []
        for row in module.print().splitlines():
            if row.startswith(('value ', 'endblock ')):
                body, site = row.split(' site ')
                site, span = site.split(' span ')
                op = body.split()[2 if row.startswith('value ') else 1]
                start, end = map(module.offset, site.split('-'))
                lo, hi = map(module.offset, span.split('-'))
                result.append((op, source[start:end], source[lo:hi]))
        return result

    source = b'''--!lub
systems function both(a: bool, b: bool): bool return (a and b) end
systems function twice(n: i32): i32 return n+n end
systems function main(): i32
    return twice((10 +
        11) * 2) - 84
end
'''
    rows = slices(source)
    assert ('bool.and', b'and', b'a and b') in rows
    assert ('bool.join', b'and', b'(a and b)') in rows
    inner = b'(10 +\n        11)'
    call = b'twice(' + inner + b' * 2)'
    assert ('add.chk', b'+', inner) in rows
    assert ('mul.chk', b'*', inner + b' * 2') in rows
    assert ('call', b'twice', call) in rows
    assert ('sub.chk', b'-', call + b' - 84') in rows

    source = (ROOT / 'tests/p2/views.lub').read_bytes()
    rows = slices(source)
    assert ('index.addr', b'[', b'dst[i]') in rows
    assert ('sub.chk', b'-', b'#src-1') in rows
    assert ('sub.chk', b'-', b'#src-1-i') in rows
    assert ('index.chk', b'[', b'src[#src-1-i]') in rows
    assert ('slice.chk', b'sub', b'a:sub(inc(0), inc(3))') in rows
    text = module_case(compiler, source)
    short = text.replace('span 10:9-10:15', 'span 10:9-10:13', 1)
    assert short != text
    reject_module(short)

    rows = slices((ROOT / 'tests/p2/places.lub').read_bytes())
    assert ('ptr.load', b':', b'v:sub(1, 3)') in rows
    assert ('view.index.chk', b'[', b'v:sub(1, 3)[0]') in rows
    assert ('ptr.addr', b'v', b'v:sub(1, 3)[0].x') in rows


def module_cases(compiler):
    edges = [[('fall', 1)], [('fall', 3), ('taken', 2)], [('fall', 4)], [('fall', 4)],
             [('taken', 1)], [], [('unwind', 2, 5)]]
    blocks = [p2_module.Block(n, 0, versions=rows) for n, rows in enumerate(edges)]
    assert p2_module.rpo(blocks) == [0, 1, 3, 2, 4, 5, 6]
    source = b'--!lub\n-- \xc3\xa9\nsystems function main(): i32\n    return 40 + 2\nend\n'
    text = module_case(compiler, source)
    assert re.search(r'add.chk i32 .* site 4:15-4:16 span 4:12-4:18$', text, re.M)
    for old, new in [('4:12-4:18', '4:15-4:16'), ('4:12-4:18', '4:12-4:14'),
                     ('4:15-4:16', '4:16-4:15'), ('4:15-4:16', '4:15-4:200'),
                     ('layout 0 1', 'layout 1 1'), ('profile scalar', 'profile other'),
                     ('block 0 0', 'block 0 1'), ('value 0 ', 'value 9 '),
                     ('fall 1', 'fall 2'), ('module ', 'module  ')]:
        assert old in text
        reject_module(text.replace(old, new, 1))
    assert module_case(compiler, source) == text
    tool = ROOT / 'tools/p2_module.py'
    assert run([sys.executable, '-B', tool, '--compiler', compiler], source) == (text.encode(), b'')
    assert run([sys.executable, '-B', tool], text.encode()) == (text.encode(), b'')
    assert not run([sys.executable, '-B', tool], text[:-1].encode(), status=1)[0]


def rebind_cases(dump):
    functions = {f.name: f for f in parse(dump)[1]}

    def parameter(block, slot):
        return next(r[1] for r in block.versions if r[0] == 'param' and r[3] == slot)

    def reject(fn, row):
        section = dump.index(f'func {fn} ')
        original = ' '.join(map(str, row)) + '\n'
        offset = dump.index('\n' + original, section) + 1
        stale = ' '.join(map(str, (*row[:-1], row[-1]-1))) + '\n'
        try:
            parse(dump[:offset] + stale + dump[offset+len(original):])
        except ValueError as exc:
            assert 'local SSA' in str(exc)
        else:
            raise AssertionError((fn, row))

    for fn, op, slot in [('write', 24, 1), ('advance', 15, 2), ('advance', 14, 2), ('get', 1, 1)]:
        block, value = next((b, v) for b in functions[fn].blocks for v in b.values
                            if v[1] == op and v[4 if op == 14 else 3] == slot)
        use = ('use', value[0], parameter(block, slot))
        assert use in block.versions
        reject(fn, use)
    addr = next(b for b in functions['write'].blocks if b.exit[0] == 21)
    base = ('base', parameter(addr, 3))
    assert base in addr.versions
    reject('write', base)
    address = next(r for r in addr.versions if r[0] == 'address')
    fall = next(r for r in addr.versions if r[0] == 'fall')
    assert address[2] == -2 and fall[-1] == address[1]
    store = functions['write'].blocks[fall[1]]
    dest = next(r for r in store.versions if r[0] == 'param' and r[-1] == -1)
    assert dest[2] == address[2] and dest[1] != address[1]
    reject('write', address)
    reject('write', fall)
    reject('write', dest)
    join = next(b for b in functions['get'].blocks if b.exit[0] == 14)
    reject('get', next(r for r in join.versions if r[0] == 'taken'))
    assert {b.exit[1] for b in functions['main'].blocks for r in b.versions if r[0] == 'bind'} == {1, 3}


def version_cases(compiler, image, dump):
    functions = {f.name: f for f in parse(dump)[1]}
    alias = functions['alias']
    assert {b.exit[1] for b in alias.blocks for r in b.versions if r[0] == 'bind'} == {1}
    update = functions['update']
    assignment = next(b for b in update.blocks if any(r[0] == 'unwind' for r in b.versions))
    rows = {r[0]: r for r in assignment.versions}
    old, new = rows['unwind'][-2], rows['bind'][1]
    assert rows['unwind'][-1] == rows['error'][-1]
    unwind = rows['unwind']
    guard = next(v for v in assignment.values if v[0] == unwind[1])
    assert unwind[3] == guard[5]
    original = ' '.join(map(str, unwind)) + '\n'
    stale = ' '.join(map(str, (*unwind[:3], guard[5]+1, *unwind[4:]))) + '\n'
    try:
        parse(dump.replace(original, stale, 1))
    except ValueError as exc:
        assert 'local SSA' in str(exc)
    else:
        raise AssertionError('unwind accepted a stale effect token')
    handler = update.blocks[rows['unwind'][2]]
    assert any(r[0] == 'param' and r[2:] == (0, -1) for r in handler.versions)
    assert ('param', old, 2, 1) in assignment.versions
    assert old != new and rows['fall'][-1] == new
    for tag, replacement in [('unwind', new), ('error', old), ('fall', old), ('use', new),
                             ('bind', old), ('param', new), ('taken', new)]:
        row = rows[tag] if tag in rows else next(r for b in update.blocks for r in b.versions
                                                if r[0] == tag and len(r) > 2)
        original = ' '.join(map(str, row)) + '\n'
        edited = ' '.join(map(str, (*row[:-1], replacement))) + '\n'
        assert original in dump and original != edited
        try:
            parse(dump.replace(original, edited, 1))
        except ValueError as exc:
            assert 'local SSA' in str(exc)
        else:
            raise AssertionError(tag)
    locals_ = ''.join(f'local v{i}: i32 = {i}\n' for i in range(128))
    wide = '--!lub\nsystems function main(): i32\n' + locals_ + 'return v127-v0 end\n'
    check(compiler, image, wide.encode(), 127)
    values = '+'.join(f'v{i}' for i in range(128))
    full = ('--!lub\nsystems static a: [1]i32 = {0}\nsystems function main(): i32\n'
            + locals_ + f'a[0] = {values}\nreturn a[0]-8128 end\n')
    trace = check(compiler, image, full.encode())
    assert max(len(line.split())-2 for line in trace.splitlines() if line.startswith('fall ')) == 129
    source = b'--!lub\nsystems function main(): i32 local x: i32 = 99 x = 0 return x end\n'
    check(compiler, image, source)
    assert run(['objdump', '-d', image])[0].count(b'mov    %rax,-0x10(%rbp)') == 1


def malformed(dump):
    lines = dump.splitlines()
    for prefix, field, replacement in [
        ('endblock stack.check ', 1, 'poll'), ('endblock poll ', 1, 'stack.check'),
        ('block 1 ', 2, '0'), ('endblock ret ', 3, '0'),
        ('endblock back ', 2, '0'), ('endblock cbr ', 2, '9999'),
        ('value 0 ', 6, '0'), ('value 2 ', 6, '-1'),
        ('value 4 ', 4, '4'), ('value 4 ', 3, 'i64'),
    ]:
        altered = lines.copy()
        at = next(i for i, line in enumerate(lines) if line.startswith(prefix))
        words = altered[at].split()
        assert words[field] != replacement
        words[field] = replacement
        altered[at] = ' '.join(words)
        try:
            parse('\n'.join(altered))
        except ValueError:
            continue
        raise AssertionError(altered[at])


def void_cases(compiler, image, dump):
    assert dump.count(' call void ') == dump.count('endblock next ') == 7
    assert 'func empty 0 void 0' in dump and 'void 5 i8 i16 f64 const.bytes record.' in dump
    for old, new in (
        ('func empty 0 void', 'func empty 0 i32'),
        ('func note 1 i32 1 i32', 'func note 1 i32 1 void'),
        ('call void 0 0', 'call i32 0 0'),
        ('call void 0 0', 'call void 3 0'),
        ('call void 4 0', 'call void 0 0'),
        ('endblock next 0', 'endblock ret 0'),
        ('endblock next 0', 'endblock next 1'),
        ('const i32', 'const void'),
    ):
        assert old in dump
        try:
            parse(dump.replace(old, new, 1))
        except ValueError:
            continue
        raise AssertionError((old, new))
    for body in (
        'local x = sink(1) return 0', 'return sink(1)', 'sink() return 0',
        'sink(true) return 0', 'sink(sink(1)) return 0', 'sink(1, 2) return 0',
    ):
        data = ('--!lub\nsystems function sink(x: i32) end\n'
                f'systems function main(): i32 {body} end\n').encode()
        out, err = run([compiler], data, status=1)
        assert not out and b'invalid' in err
    for source in (
        'systems function f() return 1 end\nsystems function main(): i32 f() return 0 end',
        'systems function f() end\n@nopoll systems function main(): i32 f() return 0 end',
        'systems function f(): i32 end\nsystems function main(): i32 return f() end',
    ):
        out, err = run([compiler], b'--!lub\n' + source.encode(), status=1)
        assert not out and b'invalid' in err
    check(compiler, image, b'--!lub\nsystems function f() f() end\n'
          b'systems function main(): i32 f() return 0 end\n', 134, trap=b'stack exhausted')
    check(compiler, image, b'--!lub\nsystems function f(a:i32,b:i32) end\n'
          b'systems function main(): i32 f(1//0,2147483647+1) return 0 end\n',
          134, trap=b'zero divisor')


def kernel_views():
    library = (ROOT / 'systems/array.lub').read_text()
    return (library + """
systems function subtract(x: i64, y: i64): i64
    return x-y
end
systems static data: [4]i64 = {10, 20, 30, 40}
systems static dest: [8]i64 = {..zero}
systems static flags_in: [1]u8 = {10}
systems static ids: [4]usize = {..zero}
systems static saved: [4]usize = {..zero}
systems static keys_in: [4]i64 = {3, -1, 3, 2}
systems static observed: i64 = 0
systems function exercise(bounds: []const i64, groups: []const usize): !ArrayError
    try array_interval_index(bounds, keys_in:view(), dest:view())
    try array_group_count(groups, 2, saved:view())
    local n = try array_total_value(ArrayTotal{hi = -1, lo = -1 as u64})
    local total = try array_sum(data:view())
    if total ~= 100 then return error(ArrayError.Domain) end
    local selected = try array_sum_valid(data:view(), flags_in:view())
    if selected ~= 40 then return error(ArrayError.Domain) end
    local dst = dest:view()
    try array_group_sum(groups, data:view(), 2, dst:sub(4, 8))
    observed = n
    return
end
systems function main(): i32
    local a = data:view()
    local b = dest:view()
    local i = ids:view()
    local j = saved:view()
    array_equal_length(a, b:sub(0, 4))
    array_iota(4, i)
    array_copy_index(i, j)
    if j[3] ~= 3 or j[1] ~= 1 then return 1 end
    array_reverse(a, b)
    if b[0] ~= 40 or b[3] ~= 10 then return 2 end
    array_rotate(-1, a, b)
    if b[0] ~= 40 or b[1] ~= 10 then return 3 end
    if array_cat(a, a, b) ~= 8 or b[7] ~= 40 then return 4 end
    if array_where(flags_in:view(), 4, i:sub(0, 1)) ~= 2 or i[0] ~= 0 then return 5 end
    if array_where(flags_in:view(), 4, i) ~= 2 or i[0] ~= 1 or i[1] ~= 3 then return 6 end
    if array_compress(flags_in:view(), a, b) ~= 2 then return 7 end
    if b[0] ~= 20 or b[1] ~= 40 or b[2] ~= 30 then return 8 end
    if not array_contains(a, 30) then return 9 end
    local keys = keys_in:view()
    array_grade(keys, i, j)
    if i[0] ~= 1 or i[1] ~= 3 or i[2] ~= 0 or i[3] ~= 2 then return 10 end
    array_grade_down(keys, i, j)
    if i[0] ~= 0 or i[1] ~= 2 or i[2] ~= 3 or i[3] ~= 1 then return 11 end
    local flags = flags_in:view()
    flags[0] = 255
    array_unique_mask(keys, flags)
    if flags[0] ~= 251 then return 12 end
    array_member(keys, keys:sub(0, 1), flags)
    if flags[0] ~= 245 then return 13 end
    if array_take(-5, a, b) ~= 5 or b[0] ~= 0 or b[4] ~= 40 then return 14 end
    if array_drop(-1, a, b) ~= 3 or b[0] ~= 10 or b[2] ~= 30 then return 15 end
    local bad_bounds = exercise(keys, i)
    if b[0] ~= 10 or observed ~= 0 then return 16 end
    local bad_group = exercise(a, i)
    if b[0] ~= -1 or observed ~= 0 then return 17 end
    i[0] = 1
    i[1] = 0
    i[2] = 1
    i[3] = 1
    local good = exercise(keys:sub(1, 3), i)
    if observed ~= -1 or j[0] ~= 1 or j[1] ~= 3 then return 18 end
    if b[0] ~= 1 or b[1] ~= 0 or b[2] ~= 1 or b[3] ~= 0 then return 19 end
    if b[4] ~= 20 or b[5] ~= 80 then return 20 end
    if array_reduce(subtract, 99, a) ~= -20 then return 21 end
    if array_reduce(subtract, 99, a:sub(0, 0)) ~= 99 then return 22 end
    array_scan(subtract, a, b)
    if b[0] ~= 10 or b[1] ~= -10 or b[2] ~= 20 or b[3] ~= -20 then return 23 end
    return 0
end
""").encode()


def view_cases(compiler, image, dump):
    _, functions = parse(dump)
    copy = next(f for f in functions if f.name == 'copy')
    branch = next(b for b in copy.blocks if b.exit[0] == 14)
    store = next(b.number for b in copy.blocks if b.exit[0] == 22)
    for old, new in (
        (f'endblock cbr {branch.exit[1]} ', f'endblock cbr {store} '),
        ('index.store 1', 'index.store 0'), ('index.addr 1', 'index.addr 0'),
        ('index.chk i64', 'index.chk u8'), ('slice.chk view.2', 'slice.chk const.view.2'),
        ('static.view view.2', 'static.view const.view.2'),
        ('const.view.2 view.2', 'const.view.2 const.view.2'),
    ):
        assert old in dump
        try:
            parse(dump.replace(old, new, 1))
        except ValueError:
            continue
        raise AssertionError((old, new))
    base = b'--!lub\nsystems static a: [3]i16 = {3,-2,9}\nsystems function main(): i32 local v = a:view() '
    for statement in (b'v[-1] = 1//0', b'v[3] = 1//0', b'local x = v[3]',
                      b'local x = v:sub(2,1)', b'local x = v:sub(0,4)', b'local x = v:sub(-1,1)'):
        check(compiler, image, base + statement + b' return 0 end\n', 134, trap=b'index out of bounds')
    for ty, value in [('i8', '-7'), ('i16', '-300'), ('u16', '60000'), ('i32', '-99999'),
                      ('u32', '4000000000'), ('u64', '9999999999'), ('bool', 'true')]:
        check(compiler, image, f"""--!lub
systems static a: [3]{ty} = {{..zero}}
systems function get(): {ty} return {value} end
systems function main(): i32
    local v = a:view()
    local s = v:sub(1, 3)
    s[0] = get()
    if v[1] ~= {value} or v[0] == {value} or v[2] == {value} then return 1 end
    return 0
end
""".encode())
    for body in ('v[0] = 1', 'local w = v:sub(0, 1) w[0] = 1', 'set(v)', 'local x = v[true]'):
        src = f"""--!lub
systems function set(x: []i64) x[0] = 1 end
systems function bad(v: []const i64) {body} end
systems function main(): i32 return 0 end
"""
        out, err = run([compiler], src.encode(), status=1)
        assert not out and b'invalid' in err


def callback_cases(compiler, image, dump):
    local_pointer = b"""--!lub
struct Box n: i32 end
systems function main(): i32
    local b = Box{n = 42}
    local p: *Box = &b
    return p.n - 42
end
"""
    binary, err = run([compiler], local_pointer)
    assert not err
    image.write_bytes(binary)
    image.chmod(0o700)
    assert run([image]) == (b'', b'')
    _, functions = parse(dump)
    update = next(f for f in functions if f.name == 'update')
    branch = next(b for b in update.blocks if b.exit[0] == 14)
    store = next(b.number for b in update.blocks if b.exit[0] == 25)
    address = next(line for line in dump.splitlines() if ' func.addr ' in line)
    for old, new in (
        (f'endblock cbr {branch.exit[1]} ', f'endblock cbr {store} '),
        ('field.store 0 ', 'field.store 1 '), ('field.addr 0 ', 'field.addr 9 '),
        ('record.addr const.ptr.', 'record.addr ptr.'), ('record.addr ptr.', 'record.addr const.ptr.'),
        ('call.indirect i64 1 2', 'call.indirect i64 0 2'),
        ('call.indirect i64 1 2', 'call.indirect i64 1 1'),
        (address, address.replace(' 0 0 -1 ', ' 1 0 -1 ')),
    ):
        assert old in dump and old != new
        try:
            parse(dump.replace(old, new, 1))
        except ValueError:
            continue
        raise AssertionError((old, new))
    for decl in ('systems function bad(p: *const Box) p.n = 1 end',
                 'systems function bad(b: Box) store(&b) end',
                 'systems function bad(b: Box) store(&b.n) end',
                 'systems function bad(f: fn(i64): i64): i64 return f(true) end',
                 '@nopoll systems function bad(f: fn(i64): i64): i64 return f(1) end'):
        data = f"""--!lub
struct Box n: i64 end
systems function store(p: *Box) p.n = 1 end
{decl}
systems function main(): i32 return 0 end
"""
        out, err = run([compiler], data.encode(), status=1)
        assert not out and b'invalid' in err, (decl, err)


def condition_cases(compiler, image, dump):
    for old, new in [('array 2 1 4', 'array 2 4 4'), ('array 2 1 4', 'array 2 1 0'),
                     ('slice.chk view.1 -3', 'slice.chk view.1 -4'),
                     ('index.addr -3', 'index.addr -4'), ('index.store -3', 'index.store -4'),
                     ('endblock drop 0', 'endblock drop 1')]:
        assert old in dump
        try:
            parse(dump.replace(old, new, 1))
        except ValueError:
            continue
        raise AssertionError((old, new))
    prefix = b'--!lub\nsystems static a: [2]i32 = {3, 4}\nsystems function main(): i32 '
    for statement in (b'a[-1] = 1//0', b'a[2] = 1//0', b'local x = a:sub(1, 3)', b'local x = a[-1]'):
        check(compiler, image, prefix + statement + b' return 0 end\n', 134, trap=b'index out of bounds')


def shared_result_cases(compiler, image):
    source = b"""--!lub
error Failure Bad end
systems static trace: i64 = 0
systems function read(n: i64): !Failure(i64)
    trace = trace*10+n
    if n == 2 then return error(Failure.Bad) end
    return n
end
systems function sum(x: i64, y: i64): !Failure(i64)
    errdefer trace = trace*10+9
    return try read(x) + try read(y)
end
systems function main(): i32
    local okay = sum(1, 3) catch e return 1 end
    if okay ~= 4 or trace ~= 13 then return 2 end
    trace = 0
    sum(2, 3) catch e
        if e ~= Failure.Bad or trace ~= 29 then return 3 end
    end
    trace = 0
    sum(1, 2) catch e
        if e ~= Failure.Bad or trace ~= 129 then return 4 end
        return 0
    end
    return 5
end
"""
    check(compiler, image, source)
    text = module_case(compiler, source)
    rows = text.splitlines()
    switches = [i for i, row in enumerate(rows) if row.startswith('switch.u32 ')]
    assert len(switches) == 2
    for i in switches:
        tag = rows[i-1].split()
        branch = rows[i].split()
        continuation = rows[i+1].split()
        assert tag[2:4] == ['result.tag.load', 'u32']
        assert branch[2] == tag[1] and branch[7] == tag[4]
        assert branch[5] == continuation[1] and branch[9].endswith('.0')
        assert continuation[3] == branch[1] and rows[i+2].split()[2] == 'result.payload'
        for field in (2, 5, 6, 7, 9, 10, 11):
            bad = branch.copy()
            bad[field] = '99999.0' if field in (5, 9) else '99999'
            reject_module(text.replace(rows[i], ' '.join(bad), 1))
        reject_module(text.replace(rows[i+1]+'\n', '', 1))


def foreign_stack_case(compiler, image):
    template = b"""--!lub
systems function increment(n: i64): i64 return n+1 end
systems function invoke(cb: fn(i64): i64): i64 return cb(41) end
systems function main(): i32 return i32(CALL)-42 end
"""

    def small_stack():
        resource.setrlimit(resource.RLIMIT_STACK, (16384, 16384))

    for call in (b'increment(41)', b'invoke(increment)'):
        source = template.replace(b'CALL', call)
        dump = check(compiler, image, source)
        plain, stderr = run([compiler], source)
        assert not stderr
        image.write_bytes(plain)
        result = subprocess.run([image], capture_output=True, env={}, preexec_fn=small_stack, timeout=20)
        if call == b'increment(41)':
            assert (result.returncode, result.stdout, result.stderr) == (0, b'', b'')
        else:
            assert (result.returncode, result.stdout, result.stderr) == (
                134, b'', f'lub1: stack exhausted at byte {source.index(b"cb(41)") + 2}\n'.encode()), result
        assert re.search(r' stack.check.foreign void 4096 0 .*\nvalue \d+ call.indirect ', dump)
        reject_value(dump, 'stack.check.foreign', 4, '0')
        module = module_case(compiler, source)
        reserve = next(row for row in module.splitlines() if ' stack.check.foreign ' in row)
        reject_module(module.replace(reserve+'\n', '', 1))
    outgoing = b"""--!lub
systems function add(a: i64, b: i64, c: i64, d: i64, e: i64, f: i64, g: i64, h: i64): i64
    return a+b+c+d+e+f+g+h
end
systems function main(): i32
    local callee = add
    return i32(callee(1, 2, 3, 4, 5, 6, 7, 8))-36
end
"""
    dump = check(compiler, image, outgoing)
    assert ' call.value ' in dump
    # The 4 KiB foreign reserve is additional to the two stack arguments.
    assert b'-0x1010(%rsp),%r11' in run(['objdump', '-d', image])[0]
    print('P2 shared result switch and foreign-call stack reserve passed')


def result_cases(compiler, image, dump):
    assert dump.count(' result.switch void ') == 2 and dump.count(' ok.void ') == 3
    reject_value(dump, 'result.switch', 5, '0')
    for old, new in [('ok.void result.void.', 'ok.void record.'), ('result.switch void ', 'result.switch i32 '),
                     ('cast.wrap u8', 'cast.wrap f32'),
                     ('cast.wrap i8', 'conv.chk i8'), ('endblock next ', 'endblock ret ')]:
        assert old in dump
        try:
            parse(dump.replace(old, new, 1))
        except ValueError:
            continue
        raise AssertionError((old, new))
    prefix = b'--!lub\nerror E Bad end\nerror F Other end\nsystems function empty(): !E return end\n'
    for declaration in (b'bad(): !F try empty() return end', b'bad(): !E return 1 end',
                        b'bad(): !E local x = try empty() return end',
                        b'bad(): !E(i32) return end', b'bad(): !E try full() return end',
                        b'bad() local x = true as u8 end', b'bad() local x = 1 as f64 end'):
        src = (prefix + b'systems function full(): !E(i32) return 1 end\nsystems function ' +
               declaration + b'\nsystems function main(): i32 return 0 end\n')
        out, err = run([compiler], src, status=1)
        assert not out and b'invalid' in err, (declaration, err)
    check(compiler, image, b'--!lub\nsystems function main(): i32 local x = u8(511) return 0 end\n',
          134, trap=b'conversion range')
    for signed in ('i', 'u'):
        for width in ('8', '16', '32', '64', 'size'):
            ty = signed + width
            bits = 64 if width == 'size' else int(width)
            expected = -1 if signed == 'i' else (1 << bits)-1
            check(compiler, image, f"""--!lub
systems function main(): i32
    local x: {ty} = -1 as {ty}
    if x ~= {expected} then return 1 end
    if x as u8 ~= 255 then return 2 end
    return 0
end
""".encode())


def scope_cases(compiler, image, dump):
    for old, new in [('leave 3 ', 'leave 0 '), ('bnot u8', 'bnot i32'),
                     ('fneg f64', 'bnot f64'), ('load i32 6 ', 'load i32 2 ')]:
        assert old in dump, old
        try:
            parse(dump.replace(old, new, 1))
        except ValueError:
            continue
        raise AssertionError((old, new))
    prefix = b'--!lub\nsystems function main(): i32 '
    for body in (b'if true then local x: i32 = 1 end return x',
                 b'if false then local x: i32 = 1 else return x end return 0',
                 b'local x = 1 while false do local x = 2 end return 0'):
        out, err = run([compiler], prefix + body + b' end\n', status=1)
        assert not out and b'invalid' in err
    for ty, value in [('i32', '-2147483648'), ('i64', '-9223372036854775808'), ('u8', '1')]:
        body = f'local x: {ty} = {value} local y = -x return 0 end\n'
        check(compiler, image, prefix + body.encode(), 134, trap=f"{ty} overflow '-'".encode())
    many = prefix + b'if true then local x = 1 end ' * 129 + b'return 0 end\n'
    assert run([compiler], many)[0].startswith(b'\x7fELF')
    assert b'full IR unavailable' in run([compiler], many.replace(b'--!lub', b'--!lub\n--!dump', 1), status=1)[1]


def generated():
    rng = Random(20261221)

    def tree(depth):
        if not depth or rng.randrange(6) == 0:
            n = rng.randint(0, 200)
            return str(n), n
        lhs, x = tree(depth-1)
        rhs, y = tree(depth-1)
        op, value = rng.choice([('+%', x+y), ('-%', x-y), ('*%', x*y),
                                ('&', x & y), ('|', x | y), ('~', x ^ y)])
        return f'({lhs} {op} {rhs})', (value + 2**31) % 2**32 - 2**31

    for i in range(64):
        expr, answer = tree(7)
        yield f'''--!lub
systems function main(): i32
    local n: i32 = {expr}
    if n ~= {answer} then return {i+1} end
    return 0
end
'''.encode()


def pressure() -> bytes:
    cases = [
        ("i32(wide)", 17), ("i32(real)", 9), ("i32(data[1])", 66),
        ("i32(#data)", 3), ("item.n", 11), ("x//3", 5), ("x%3", 2),
        ("x << 2", 68), ("x >> 2", 4), ("x*3", 51), ('i32(#"four")', 4),
        ("saved", 13), ("x+(x*(x-1))", 289), ("i32(real%4.0)", 1),
        ("i32(small%4.0)", 1), ("inc(x)", 18), ("x-20", -3),
    ]
    lines = [
        '--!lub', 'struct Item n: i32 end', 'systems static saved: i32 = 13',
        'systems function inc(x: i32): i32 return x+1 end',
        'systems function main(): i32', 'local x: i32 = 17',
        'local wide: i64 = 17', 'local real: f64 = 9.5', 'local small: f32 = 9.5',
        'local data = "ABC"', 'local item = Item{n = 11}',
    ]
    for i, (expr, expected) in enumerate(cases, 1):
        value = f'({expr})'
        for _ in range(5):
            value = f'(x+{value})'
        lines.append(f'if {value} ~= {85+expected} then return {i} end')
    lines.append('return 0 end')
    return ('\n'.join(lines) + '\n').encode()


def operands() -> bytes:
    """Left operands held in R8-R11 against direct-operand subtraction, mixed
    checked and wrapping arithmetic, and signed and unsigned comparisons."""
    def wrap(value: int, bits: int) -> int:
        return (value + (1 << (bits - 1))) % (1 << bits) - (1 << (bits - 1))

    lines: list[str] = ['--!lub']
    calls: list[str] = []
    arithmetic: list[tuple[str, str, int, int, int, int]] = []
    for ty, bits in (('i32', 32), ('i64', 64)):
        for a, b, c in ((7, -3, 5), (123456, -654321, 99), (0, -1, 1)):
            arithmetic.append((ty, 'a-(b-c)', a, b, c, a - (b - c)))
            arithmetic.append((ty, '(a-b)-(c-a)', a, b, c, (a - b) - (c - a)))
            arithmetic.append((ty, 'a ~ (b & (c | a))', a, b, c, a ^ (b & (c | a))))
        for a, b, c in ((-2147483000, 1000, -7), (2147483000, 3000, 77)):
            inner = wrap(b * wrap(c + a, bits), bits)
            arithmetic.append((ty, 'a -% (b *% (c +% a))', a, b, c, wrap(a - inner, bits)))
    for n, (ty, expr, a, b, c, value) in enumerate(arithmetic, 1):
        lines.append(f'systems function w{n}(a: {ty}, b: {ty}, c: {ty}): {ty} return {expr} end')
        calls.append(f'if w{n}({a}, {b}, {c}) ~= {value} then return {n} end')
    tests: list[tuple[str, Callable[[int, int], bool]]] = [
        ('<', operator.lt), ('<=', operator.le), ('>', operator.gt),
        ('>=', operator.ge), ('==', operator.eq), ('~=', operator.ne)]
    pairs = (('i32', -5, 3), ('i64', -5, 3), ('i32', 3, 3),
             ('u32', 4000000000, 3), ('u64', 18000000000000000000, 3))
    n = len(arithmetic)
    for ty, a, b in pairs:
        for op, holds in tests:
            n += 1
            lines.append(f'systems function c{n}(a: {ty}, b: {ty}, z: {ty}): bool '
                         f'return (a+(z-z)) {op} (b+(z-z)) end')
            calls.append(f'if c{n}({a}, {b}, 0) ~= {"true" if holds(a, b) else "false"} then return {n} end')
    lines += ['systems function main(): i32', *calls, 'return 0 end']
    return ('\n'.join(lines) + '\n').encode()


def overflows() -> list[tuple[bytes, bytes]]:
    """Checked arithmetic traps with its left operand held in a register."""
    cases = (('i32', 'a+(b+c)', '2147483000, 600, 100'), ('i32', 'a-(b-c)', '-2147483000, 600, -100'),
             ('i32', 'a*(b+c)', '80000, 30000, 1'), ('i64', 'a+(b+c)', '9223372036854775000, 700, 200'),
             ('i64', 'a-(b-c)', '-9223372036854775000, 700, -200'),
             ('i64', 'a*(b+c)', '4611686018427387904, 1, 1'))
    return [(f'--!lub\nsystems function f(a: {ty}, b: {ty}, c: {ty}): {ty} return {expr} end\n'
             f'systems function main(): i32 local r = f({args}) return 0 end\n'.encode(),
             f'{ty} overflow \'{expr[1]}\''.encode())
            for ty, expr, args in cases]


def library_case(compiler, eidolon, vector, image):
    library = (ROOT / 'systems/minimal.lub').read_bytes()
    consumer = (ROOT / 'tests/p2/library/main.lub').read_bytes().removeprefix(b'--!lub\n')
    source = library + consumer
    check(compiler, image, source, expected=b'library out\n', stderr=b'library err\n')
    for binary, platform, profile in ((compiler, 'linux', 'scalar'),
                                       (eidolon, 'eidolon', 'scalar'),
                                       (vector, 'linux', 'avx2')):
        module_case(binary, source, platform, profile)
    with open('/dev/full', 'wb') as full:
        result = subprocess.run([image], stdout=full, stderr=subprocess.PIPE, timeout=20)
    assert (result.returncode, result.stderr) == (33, b''), result

    # Either length mismatch must trap before the copy, even with an empty view.
    for dest, src in ((0, 1), (1, 0)):
        check(compiler, image, library + f"""
systems static copy_bytes: [1]u8 = {{0}}
systems function main(): i32
    mem_copy(copy_bytes:sub(0, {dest}), copy_bytes:sub(0, {src}))
    return 0
end
""".encode(), 134, trap=b'index out of bounds')
    print('P2 minimal systems library: all three builds verified, Linux consumer and failure cases passed')


def bootstrap_coverage(directory, seed, compiler):
    root = ROOT / 'bootstrap/lub1'
    units = (root / 'manifest').read_text().splitlines()
    sources = {unit: (root / unit).read_bytes() for unit in units if unit != '@platform'}
    sources['@platform'] = (root / 'linux.lub').read_bytes()
    probe = (ROOT / 'tests/p2/native/coverage.lub').read_bytes()
    strict = directory / 'strict'
    strict.write_bytes(run([seed], b''.join(probe if u == 'ir-text.lub' else sources[u] for u in units))[0])
    strict.chmod(0o700)
    for target, overrides in (
        ('linux', {}),
        ('avx2', {'hardware.lub': (root / 'hardware-avx2.lub').read_bytes()}),
        ('eidolon', {'@platform': (ROOT / 'platform/eidolon/s3.lub').read_bytes()}),
    ):
        source = b''.join(overrides.get(u, sources[u]) for u in units)
        expected = re.findall(rb'^systems function (\w+)\(', source, re.M)
        image, names = run([strict], source)
        assert expected and names.splitlines() == expected, target
        assert image.startswith(b'\x7fELF') and run([compiler], source) == (image, b''), target
        print(f'P2 bootstrap {target}: {len(expected)} functions verified, no fallback')


def native_verifier(directory):
    seed = directory / 'seed'
    obj = directory / 'seed.o'
    verifier = directory / 'verify'
    run(['as', '--64', '-o', obj, 'bootstrap/x86_64/lub0.s'])
    run(['ld', '-o', seed, obj])
    root = ROOT / 'bootstrap/lub1'
    units = (root / 'manifest').read_text().splitlines()
    paths = [root / ('linux.lub' if u == '@platform' else u) for u in units if u != 'main.lub']
    paths.append(ROOT / 'tests/p2/native/verify.lub')
    verifier.write_bytes(run([seed], b''.join(p.read_bytes() for p in paths))[0])
    verifier.chmod(0o700)
    run([verifier])
    return seed


def reject_value(dump, op, field, replacement):
    lines = dump.splitlines()
    index = next(i for i, line in enumerate(lines) if line.startswith('value ') and line.split()[2] == op)
    fields = lines[index].split()
    assert fields[field] != replacement
    fields[field] = replacement
    lines[index] = ' '.join(fields)
    try:
        parse('\n'.join(lines) + '\n')
    except ValueError:
        return
    raise AssertionError((op, field, replacement))


def main():
    with tempfile.TemporaryDirectory() as tmp:
        compiler = Path(tmp) / 'compiler'
        image = Path(tmp) / 'image'
        seed = native_verifier(Path(tmp))
        run(['sh', 'tools/build_lub1.sh', compiler, seed])
        bootstrap_coverage(Path(tmp), seed, compiler)
        eidolon = Path(tmp) / 'eidolon'
        vector = Path(tmp) / 'avx2'
        run(['sh', 'tools/build_lub1_eidolon.sh', eidolon, seed])
        run(['env', 'LUB1_HARDWARE_PROFILE=avx2', 'sh', 'tools/build_lub1.sh', vector, seed])
        for decl, name in (
            (b'systems function name(): []const u8 return "lub" end', b'name'),
            (b'systems static a: [4]u8 = {..zero}\nsystems function g(): []u8 return a:view() end', b'g'),
        ):
            source = decl + b'\nsystems function main(): i32 return i32(' + name + b'()[0]) end\n'
            out, err = run([compiler], source, status=1)
            assert not out and b'invalid' in err
            check(compiler, image, b'--!lub\n' + source, 108 if name == b'name' else 0)
        fixtures = sorted(Path(__file__).parent.glob('*.lub'))
        forms = [ROOT / 'tests/forms' / f'{name}.lub' for name in
                 ('catch', 'catch_payloads', 'defer', 'error_values', 'literals', 'records', 'statics')]
        systems = [ROOT / 'tests' / path for path in
                   ('bootstrap/m1_smoke.lub', 'l8/forms.lub', 'l8/hash_table.lub', 'l8/abi.lub', 'l9/program.lub', 'l9/abi.lub', 'l9/fenv.lub')]
        module_cases(compiler)
        shared_result_cases(compiler, image)
        foreign_stack_case(compiler, image)
        span_cases(compiler)
        check_removal(seed, compiler, image)
        declaration_cases(compiler)
        effect_cases(compiler, image)
        for path in fixtures + forms + systems:
            source = path.read_bytes()
            module = module_case(compiler, source)
            if path.stem == 'unwind':
                assert any(list(map(int, row.split()[1:])) != list(range(len(row.split())-1))
                           for row in module.splitlines() if row.startswith('layout '))
            for build, target_name, hardware in ((eidolon, 'eidolon', 'scalar'), (vector, 'linux', 'avx2')):
                other = module_case(build, source, target_name, hardware)
                assert other.split('\n', 1)[1] == module.split('\n', 1)[1]
            stack = path.stem == 'stack'
            dump = check(compiler, image, path.read_bytes(), 134 if stack else 0,
                         {'m1_smoke': b'm1 ok\n', 'mixed': b'mixed ok\n', 'hash_table': b'hash table ok\n'}.get(path.stem, b''),
                         b'stack exhausted' if stack else None)
            data = path.read_bytes().replace(b'--!lub\n', b'--!lub\n--!dump\n', 1)
            for target in (eidolon, vector):
                binary, trace = run([target], data)
                assert trace.decode() == dump and binary.startswith(b'\x7fELF')
                assert (binary, trace) == run([target], data)
            if path.stem == 'unwind':
                reject_value(dump, 'result.switch', 5, '1')
                reject_value(dump, 'result.switch', 3, 'i64')
                assert re.search(r' result.switch record\.\d+ .*\nvalue \d+ result.payload i64 ', dump)
                reject_value(dump, 'unwind.error', 3, 'i64')
                reject_value(dump, 'result.payload', 3, 'i32')
                reject_value(dump, 'field.init', 5, '999')
                reject_value(dump, 'bool.or', 5, '0')
            if path.stem == 'error_values':
                reject_value(dump, 'raise', 6, '-1')
                reject_value(dump, 'array.make', 5, '1')
                reject_value(dump, 'result.tag', 3, 'i32')
            if path.stem == 'hash_table':
                reject_value(dump, 'must.chk', 3, 'i64')
                reject_value(dump, 'call.value', 4, '-1')
            if path.stem == 'callbacks':
                callback_cases(compiler, image, dump)
            if path.stem == 'conditions':
                condition_cases(compiler, image, dump)
            if path.stem == 'results':
                result_cases(compiler, image, dump)
            if path.stem == 'scopes':
                scope_cases(compiler, image, dump)
            if path.stem == 'views':
                view_cases(compiler, image, dump)
            if path.stem == 'void':
                void_cases(compiler, image, dump)
            if path.stem == 'rebind':
                rebind_cases(dump)
            if path.stem == 'versions':
                version_cases(compiler, image, dump)
            if path.stem == 'loop':
                malformed(dump)
                back = next(b for b in parse(dump)[1][0].blocks if b.exit[0] == 15)
                edge = next(r for r in back.versions if r[0] == 'taken')
                assert edge[2:] == tuple(r[1] for r in back.versions if r[0] == 'param')
            if path.stem == 'direct':
                asm = run(['objdump', '-d', image])[0]
                assert b'add    %r8d,%eax' in asm and b'cmp    %rax,%r8' in asm
                assert b'%r8,%rcx' not in asm and b'movslq -0x10(%rbp),%r8' in asm
            if path.stem == 'expr':
                asm = run(['objdump', '-d', image])[0]
                assert b'%r11d,%eax' in asm and b'push   %rax' in asm
                assert b'%r11,%rcx' not in asm and b'%r8d,%eax' in asm
                assert b'.debug_line' in run(['readelf', '-SW', image])[0]
            assert dump.count('func ') == path.read_text().count('systems function ')
        print(f'P2 modules: {len(fixtures + forms + systems)} programs round-tripped on three targets')
        print('P2 forms: all seven systems programs verified on three targets and executed on Linux scalar')
        print('P2 L8/L9: six programs verified on three targets and executed on Linux scalar')
        common = (ROOT / 'tests/j7/xor-common.lub').read_bytes()
        for target, profile in ((compiler, 'scalar'), (vector, 'avx2')):
            source = common + (ROOT / f'tests/j7/xor-{profile}.lub').read_bytes()
            binary, trace = run([target], source.replace(b'--!lub\n', b'--!lub\n--!dump\n', 1))
            assert (binary, b'') == run([target], source.replace(b'--!lub', b'--!lub\n-- dump', 1))
            assert render(parse(trace.decode())).encode() == trace
            assert (b'avx.store' in trace) == (profile == 'avx2')
            module = module_case(target, source, profile=profile)
            if profile == 'avx2':
                reject_module(module.replace('profile avx2', 'profile scalar'))
                reject_value(trace.decode(), 'avx.xor', 3, 'u64')
                reject_value(trace.decode(), 'avx.store', 4, '-1')
        check(compiler, image, b'--!lub\nsystems function main(): i32 local xs: [33]i32 = {'
              + b'1,'*32 + b'2} return xs[32]-2 end\n')
        fallback = (b'--!lub\nsystems function helper() local x = 0\n' + b'x = x+1\n'*4096 +
                    b'end\nsystems function main(): i32 helper() return 0 end\n')
        image.write_bytes(run([compiler], fallback)[0])
        run([image])
        assert b'full IR unavailable for helper' in run([compiler], fallback.replace(
            b'--!lub\n', b'--!lub\n--!dump\n'), status=1)[1]
        bad = (ROOT / 'tests/p2/nopoll.lub').read_bytes().replace(b'@nopoll ', b'', 1)
        assert b'invalid' in run([compiler], bad, status=1)[1]
        stack = (ROOT / 'tests/p2/stack.lub').read_bytes().replace(b'systems function', b'@nopoll systems function')
        dump = check(compiler, image, stack, 134, trap=b'stack exhausted')
        assert 'endblock poll' not in dump and dump.count('stack.check') == 2
        bounds = (ROOT / 'tests/p2/view.lub').read_bytes().replace(b'pos < #data', b'pos <= #data')
        check(compiler, image, bounds, 134, trap=b'index out of bounds')
        arms = '\n'.join(f'elseif n == {i} then result = {i}' for i in range(1, 257))
        check(compiler, image, f"""--!lub
systems static result: i32 = 0
systems function choose(n: i32)
    if n == 0 then return
    {arms}
    else result = -1 end
end
systems function main(): i32
    choose(256)
    if result ~= 256 then return 1 end
    choose(3)
    if result ~= 3 then return 2 end
    choose(257)
    return result+1
end
""".encode())
        kernels = kernel_views()
        module_case(compiler, kernels)
        trace = check(compiler, image, kernels)
        assert trace.count('func array_') == kernels.count(b'systems function array_') >= 45
        for target in (eidolon, vector):
            data = kernels.replace(b'--!lub\n', b'--!lub\n--!dump\n', 1)
            binary, dump = run([target], data)
            assert dump.decode() == trace and (binary, dump) == run([target], data)
        library_case(compiler, eidolon, vector, image)
        check(compiler, image, pressure())
        asm = run(['objdump', '-d', image])[0]
        for reg in range(8, 12):
            assert f'%r{reg}d,%eax'.encode() in asm
        assert b'push   %rax' in asm
        check(compiler, image, operands())
        for data, error in overflows():
            check(compiler, image, data, 134, trap=error)
        for data in generated():
            check(compiler, image, data)
        for expr, error in [('(2147483647+1)+(1//0)', b'i32 overflow'),
                            ('(1//0)+(2147483647+1)', b'zero divisor'),
                            ('1 << 32', b'shift count')]:
            check(compiler, image, f'--!lub\nsystems function main(): i32 return {expr} end\n'.encode(),
                  134, trap=error)
        print('P2 native fixtures, full array library, typed views, void calls, elseif chains, register operands, overflow traps, 64 generated trees, '
              'trap order and malformed dumps passed')


if __name__ == '__main__':
    main()

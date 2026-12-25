from bisect import bisect_right
from functools import lru_cache
import re

from p2_ir import SCALARS, VIEWS, require


TABLES = ('names', 'errors', 'global', 'init', 'literal')
WIDTH = {1: 4, 2: 8, 3: 1, 4: 1, 5: 8, 9: 1, 11: 2, 12: 2, 13: 4, 14: 8, 15: 8, 16: 4, 17: 8}


def identifier(name):
    require(re.fullmatch('[a-zA-Z_][a-zA-Z_0-9]*', name), 'declaration name')


def declaration(line):
    tag, index, *fields = line.split()
    index = int(index)
    if tag in ('names', 'errors'):
        name, *members = fields
        for item in fields:
            identifier(item)
        require(len(set(members)) == len(members), 'duplicate member')
        return tag, index, name, *members
    if tag == 'global':
        name, ty, count, offset = fields
        identifier(name)
        return tag, index, name, int(ty), int(count), int(offset)
    if tag == 'init':
        ty, value = fields
        return tag, index, int(ty), int(value)
    offset, data = fields
    require(tag == 'literal' and (data == '-' or re.fullmatch('(?:[a-f0-9]{2})+', data)), 'literal encoding')
    return tag, index, int(offset), data


def fits(ty, value):
    bits = 1 if ty == 3 else WIDTH[ty]*8
    if ty in (1, 2, 9, 11, 15) or bits == 64:
        return -(1 << (bits-1)) <= value < 1 << (bits-1)
    return 0 <= value < 1 << bits


def validate(ir, rows):
    layouts, functions = ir
    tables = {tag: {} for tag in TABLES}
    names = {f.name for f in functions}
    require(len(names) == len(functions), 'duplicate function name')
    for tag, index, *fields in rows:
        require(index not in tables[tag], 'duplicate declaration')
        tables[tag][index] = fields
        if tag in ('names', 'errors', 'global'):
            require(fields[0] not in names, 'duplicate symbol')
            names.add(fields[0])
    records, errors, statics, initial, strings = (tables[tag] for tag in TABLES)
    require(set(records) == {t for t in layouts if 128 <= t < 4096}, 'record declarations')
    for ty, fields in records.items():
        require(len(fields) == 1 + len(layouts[ty][4:])//4, 'record field count')
    require(len(errors) <= 63 and sorted(errors) == list(range(len(errors))), 'error groups')
    tags = [group for group in sorted(errors) for _ in errors[group][1:]]
    require(len(tags) <= 4096, 'error tags')
    for kind, _, mask, _ in layouts.shapes.values():
        if kind in (0, 5):
            require(mask >> len(errors) == 0, 'undeclared error group')

    def check_tag(ty, value, kind):
        mask = layouts.shape(ty, kind)[1]
        require(1 <= value <= len(tags) and mask & (1 << tags[value-1]), 'error tag membership')

    visiting = set()

    @lru_cache(None)
    def storage(ty):
        require(ty not in visiting, 'recursive static layout')
        visiting.add(ty)
        result = measure(ty)
        visiting.remove(ty)
        return result

    def measure(ty):
        if ty in WIDTH:
            return WIDTH[ty], WIDTH[ty], 0
        if ty in records:
            size, align, _, _, *fields = layouts[ty]
            required = 0
            for i in range(0, len(fields), 4):
                child, _, width, boundary = fields[i:i+4]
                w, a, count = storage(child)
                require((width, boundary) == (w, a), 'static field layout')
                required += count
            return size, align, required
        if ty in VIEWS:
            return 16, 8, 0
        require(ty in layouts.shapes, 'undeclared static type')
        kind, elem, length, flags = layouts.shapes[ty]
        if kind == 3:
            width, align, count = storage(elem)
            return width*length, align, count*length
        if kind == 2:
            return 16, 8, 0
        require(kind == 5 or (kind in (1, 4) and flags & 1), 'invalid static type')
        return 8, 8, int(kind == 5)

    def leaf(ty, offset):
        while ty in records or layouts.shapes.get(ty, (None,))[0] == 3:
            if ty in records:
                fields = layouts[ty][4:]
                for i in range(0, len(fields), 4):
                    child, start, width, _ = fields[i:i+4]
                    if start <= offset < start+width:
                        ty, offset = child, offset-start
                        break
                else:
                    raise ValueError('initializer in padding')
            else:
                ty = layouts.shape(ty, 3)[0]
                offset %= storage(ty)[0]
        require(offset == 0, 'initializer inside scalar')
        return ty

    require(len(statics) <= 4096 and sorted(statics) == list(range(len(statics))), 'static numbering')
    arrays = {}
    offsets = []
    end = required = 0
    for i in range(len(statics)):
        _, ty, count, place = statics[i]
        require(0 <= count < 2**31 and (not count or ty in SCALARS), 'static count')
        width, align, needed = storage(ty)
        require(place == (end+align-1) & -align, 'static alignment')
        end = place + width*(count or 1)
        require(end <= 1 << 30, 'static extent')
        offsets.append(place)
        required += needed
        if count:
            arrays[-1-i] = (6 if ty == 4 else 4096+ty, count)
        elif layouts.shapes.get(ty, (None,))[0] == 3:
            arrays[-1-i] = (ty,)
    require(arrays == {k: v for k, v in layouts.items() if k < 0}, 'static array declarations')
    for place, (ty, value) in initial.items():
        i = bisect_right(offsets, place)-1
        require(i >= 0 and value != 0, 'initializer position or zero')
        _, root, count, base = statics[i]
        width = storage(root)[0]
        require(place-base < width*(count or 1) and leaf(root, (place-base) % width) == ty, 'initializer type')
        if ty in WIDTH:
            require(ty not in (16, 17), 'float initializer')
            require(fits(ty, value), 'initializer range')
        else:
            check_tag(ty, value, 5)
            required -= 1
    require(required == 0, 'missing error initializer')

    pool = set()
    size = 0
    for tok in sorted(strings):
        offset, data = strings[tok]
        require(0 <= tok < 1048576 and offset == size, 'literal pool offset')
        length = 0 if data == '-' else len(data)//2
        pool.add((offset, length))
        size += length
    require(size < 1048576, 'literal pool size')
    for fn in functions:
        for block in fn.blocks:
            for _, op, ty, a, b, *_ in block.values:
                if op == 2:
                    require(fits(ty, a), 'constant range')
                elif op == 12:
                    require((a, b) in pool, 'undeclared literal')
                elif op == 7:
                    require(a in statics and statics[a][1:3] == [ty, 0], 'static load type')
                elif op == 33:
                    require(a in statics, 'undeclared static address')
                    root, count = statics[a][1:3]
                    elem, _ = layouts.pointer(ty)
                    if count:
                        require(layouts.shape(elem, 3)[:2] == (root, count), 'static address shape')
                    else:
                        require(elem == root, 'static address type')
                elif op in (9, 36):
                    check_tag(ty, a, 0 if op == 9 else 5)
            kind, arg = block.exit[:2]
            if kind == 17:
                require(arg in statics and statics[arg][1:3] == [block.values[-1][2], 0], 'static store type')
            elif kind == 19:
                require(arg in strings, 'undeclared write literal')
    return [' '.join(map(str, row)) for row in sorted(rows, key=lambda r: (TABLES.index(r[0]), r[1]))]

import re
import sys
from dataclasses import dataclass, field

TYPES = {0: 'void', 1: 'i32', 2: 'i64', 3: 'i1', 4: 'u8', 5: 'usize', 6: 'bytes', 7: 'const.bytes', 9: 'i8',
         11: 'i16', 12: 'u16', 13: 'u32', 14: 'u64', 15: 'isize', 16: 'f32', 17: 'f64'}
OPS = {20: 'ok.void', 21: 'cast.wrap', 17: 'neg.chk', 18: 'bnot', 19: 'fneg', 15: 'slice.chk', 16: 'static.view', 12: 'string', 13: 'view.len', 14: 'index.chk', 6: 'conv.chk', 7: 'static.load', 8: 'ok', 9: 'error', 10: 'try', 11: 'not',
       4: 'field.load', 5: 'construct', 1: 'load', 2: 'const', 3: 'call', 43: 'add.chk', 45: 'sub.chk',
       42: 'mul.chk', 37: 'fmod.chk', 139: 'fdiv.chk', 38: 'and',
       124: 'or', 126: 'xor', 134: 'shl.chk', 135: 'shr.chk',
       136: 'add.wrap', 137: 'sub.wrap', 138: 'mul.wrap', 130: 'cmp.eq',
       131: 'cmp.ne', 60: 'cmp.lt', 62: 'cmp.gt', 132: 'cmp.le', 133: 'cmp.ge'}
OPS.update({299: 'fadd', 301: 'fsub', 298: 'fmul', 303: 'fdivf', 395: 'ffloordiv', 293: 'ffmod', 386: 'fcmp.oeq', 387: 'fcmp.une', 316: 'fcmp.olt', 318: 'fcmp.ogt', 388: 'fcmp.ole', 389: 'fcmp.oge'})
FLOW = {10: 'stack.check', 11: 'poll', 12: 'store', 13: 'ret',
        14: 'cbr', 15: 'back', 16: 'br', 17: 'static.store', 18: 'cbr.true', 19: 'write.literal', 20: 'next',
        21: 'index.addr', 22: 'index.store', 23: 'leave'}


TYPES.update({i: f'record.{i}' for i in range(128, 4096)})
VOID_RESULTS = {8192 + i: f'result.void.{i}' for i in range(128, 4096)}
TYPES.update(VOID_RESULTS)
INTEGERS = {1, 2, 4, 5, 9, 11, 12, 13, 14, 15}
VIEWS = {6: 4, 7: 4}
MUTABLE = {6}
for elem in (INTEGERS | {3, 16, 17}) - {4}:
    MUTABLE.add(4096 + elem)
    for offset, prefix in ((4096, 'view.'), (4128, 'const.view.')):
        TYPES[offset + elem] = prefix + str(elem)
        VIEWS[offset + elem] = elem
TYPE_ID = {v: k for k, v in TYPES.items()}
OP_ID = {v: k for k, v in OPS.items()}
FLOW_ID = {v: k for k, v in FLOW.items()}


def accepts(actual, wanted):
    return actual == wanted or (wanted in VIEWS and wanted not in MUTABLE
                                and VIEWS.get(actual) == VIEWS[wanted])


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


@dataclass
class Block:
    number: int
    token: int
    values: list = field(default_factory=list)
    exit: tuple = ()


@dataclass
class Function:
    name: str
    number: int
    result: int
    arity: int
    slots: tuple
    nopoll: bool
    blocks: list = field(default_factory=list)

    def verify(self, signatures, layouts):
        require(self.result in TYPES and 0 <= self.arity <= len(self.slots) <= 128
                and all(t != 0 and t in TYPES for t in self.slots), 'signature')
        require(len(self.blocks) >= 2 and self.blocks[0].exit[0] == 10
                and (self.nopoll or self.blocks[1].exit[0] == 11) and self.blocks[-1].exit[0] == 13,
                'entry stack.check, poll or final return')
        effect = 0
        live = self.arity
        active = list(range(live))
        entry_live = []
        types = []
        for index, block in enumerate(self.blocks):
            require((block.number, block.token) == (index, effect), 'block parameter')
            entry_live.append(tuple(active))
            stack = []
            void_statement = False
            for number, op, ty, a, b, token, site in block.values:
                require(not void_statement and (ty != 0 or op in (3, 10)), 'void statement position')
                require(number == len(types) and ty in TYPES and site >= 0, 'definition')
                name = OPS[op]
                ordered = name.endswith('.chk') or op in (1, 20) or 3 <= op <= 10
                require(token == (effect if ordered else -1), 'effect chain')
                effect += ordered
                if op == 1:
                    require(a in active and self.slots[a] == ty and b == 0, 'load')
                elif op == 2:
                    require(ty < 128 and ty not in VIEWS and b == 0 and -(1 << 63) <= a < 1 << 63, 'constant')
                elif op == 12:
                    require(ty == 7 and a >= 0 and b >= 0, 'string')
                elif op in (13, 14):
                    require(stack and stack.pop() == a, 'view operand')
                    if op == 13:
                        require(ty == 5 and types[a] in VIEWS and b == 0, 'length')
                    else:
                        require(b in active and VIEWS.get(self.slots[b]) == ty
                                and types[a] in INTEGERS, 'index')
                elif op == 15:
                    require(a in active and self.slots[a] == ty and ty in VIEWS, 'slice source')
                    require(len(stack) >= 2 and stack[-1] == b and types[b] in INTEGERS
                            and types[stack[-2]] in INTEGERS, 'slice bounds')
                    del stack[-2:]
                elif op == 16:
                    require(ty in MUTABLE and a >= 0 and 0 < b < 2**31, 'static view')
                elif op == 20:
                    require(ty in VOID_RESULTS and a == b == 0, 'empty success')
                elif op in (7, 9):
                    require(ty not in VIEWS and a >= 0 and b == 0 and (op == 7 or ty >= 128 and a > 0), 'static or tag')
                elif op in (6, 8, 10, 11, 17, 18, 19, 21):
                    require(stack and stack.pop() == a and b == 0, 'unary operand')
                    if op == 21:
                        require(ty in INTEGERS and types[a] in INTEGERS, 'modular cast')
                    elif op in (17, 18, 19):
                        require(ty == types[a] and ty in ((16, 17) if op == 19 else INTEGERS), 'numeric unary')
                    elif op == 11:
                        require(ty == types[a] == 3, 'boolean')
                    elif op == 8:
                        require(128 <= ty < 4096, 'success type')
                    elif op == 10:
                        require((types[a] in VOID_RESULTS if ty == 0 else 128 <= types[a] < 4096)
                                and (128 <= self.result < 4096 or self.result in VOID_RESULTS), 'propagation')
                    else:
                        require(ty < 128 and types[a] < 128 and 3 not in (ty, types[a]), 'conversion')
                elif op == 4:
                    require(stack and stack.pop() == a and types[a] in layouts, 'field operand')
                    record = layouts[types[a]]
                    require(record[3] <= b < record[3] + len(record[4:]) // 4 and
                            record[4+4*(b-record[3])] == ty, 'field type')
                elif op in (3, 5):
                    require(0 <= b <= len(stack) and a >= 0, 'arguments')
                    args = tuple(types[v] for v in stack[len(stack)-b:])
                    del stack[len(stack)-b:]
                    if op == 5:
                        require(ty in layouts and layouts[ty][3] == a and
                                layouts[ty][4::4] == args, 'record fields')
                    else:
                        require(a in signatures and signatures[a][0] == ty and
                                len(signatures[a][1]) == len(args) and
                                all(accepts(x, y) for x, y in zip(args, signatures[a][1])) and
                                (not self.nopoll or signatures[a][2]), 'call signature')
                else:
                    require(len(stack) >= 2 and stack[-2:] == [a, b], 'SSA operands')
                    del stack[-2:]
                    require(types[a] not in VIEWS and types[b] not in VIEWS and (op >= 256) == (types[a] in (16, 17)) and
                            (types[a] != 3 or op in (130, 131)) and
                            (op in (134, 135) or types[a] == types[b]), 'operand type')
                    require(ty == (3 if name.startswith(('cmp.', 'fcmp.')) else types[a]), 'result type')
                void_statement = ty == 0
                if not void_statement:
                    stack.append(number)
                types.append(ty)
            kind, arg, token, fall, taken, site = block.exit
            require(kind in FLOW and token == effect and site >= 0, 'terminator token')
            require(void_statement == (kind == 20), 'void statement terminator')
            needs_value = kind in (12, 14, 17, 18, 19, 21, 22) or (kind == 13 and self.result != 0)
            require(len(stack) == int(needs_value), 'unused or missing value')
            if kind == 10:
                require(index == 0 and arg == 0, 'stack.check')
            elif kind == 11:
                require(not self.nopoll and arg == 0 and (index == 1 or self.blocks[index+1].exit[0] == 15), 'poll')
            elif kind == 12:
                require(self.arity <= arg <= live and arg < len(self.slots)
                        and types[-1] == self.slots[arg], 'store')
                if arg == live:
                    active.append(arg)
                    live += 1
                else:
                    require(arg in active, 'inactive store')
            elif kind == 23:
                require(arg >= self.arity and arg in active, 'scope exit')
                del active[active.index(arg):]
            elif kind in (21, 22):
                require(arg in active and self.slots[arg] in MUTABLE, 'writable view')
                if kind == 21:
                    require(types[-1] in INTEGERS and self.blocks[index+1].exit[:2] == (22, arg),
                            'checked destination')
                else:
                    require(self.blocks[index-1].exit[:2] == (21, arg)
                            and types[-1] == VIEWS[self.slots[arg]], 'indexed store')
            elif kind == 19:
                require(not self.nopoll and arg >= 0 and types[-1] == 1, 'write')
            elif kind == 17:
                require(arg >= 0 and types[-1] < 128, 'static store')
            elif kind == 13:
                require(arg == 0 and (self.result == 0 or types[-1] == self.result), 'return')
            elif kind == 20:
                require(arg == 0, 'next')
            elif kind == 15:
                require(1 <= arg < index and (self.nopoll or self.blocks[index-1].exit[0] == 11)
                        and self.blocks[arg].exit[0] in (14, 18), 'unpolled back edge')
            else:
                require(index < arg < len(self.blocks) and self.blocks[arg].exit[0] != 22
                        and (self.nopoll or self.blocks[arg].exit[0] != 15)
                        and (kind not in (14, 18) or types[-1] == 3), 'branch')
            ordered = kind in (10, 11, 12, 17, 19, 21, 22)
            effect += ordered
            require(fall == (effect if ordered or kind in (14, 18, 20, 23) else -1), 'fallthrough token')
            require(taken == (effect if kind in (14, 15, 16, 18) else -1), 'branch token')
            effect += 1
        require(live == len(self.slots), 'unused slots')
        for block in self.blocks:
            kind, target = block.exit[:2]
            if kind in (14, 15, 16, 18):
                source = entry_live[block.number]
                dest = entry_live[target]
                require((source[:len(dest)] if kind == 16 else source) == dest, 'skipped initialization')


def parse(text):
    functions = []
    layouts = {}
    fn = block = None
    for line in text.splitlines():
        tag, *fields = line.split()
        nopoll = tag == 'nopoll'
        if nopoll:
            tag, *fields = fields
            require(tag == 'func', 'attribute')
        if tag == 'record' and not functions and fn is None:
            ty, size, align, packed, base, *members = map(int, fields)
            require(128 <= ty < 4096 and ty not in layouts and packed in (0, 1)
                    and align in (1, 2, 4, 8, 16) and len(members) % 4 == 0, 'layout')
            end = 0
            for i in range(0, len(members), 4):
                member, offset, width, boundary = members[i:i+4]
                require(width >= 0 and boundary in (1, 2, 4, 8, 16), 'field')
                if not packed:
                    require(align >= boundary, 'field alignment')
                    end = (end + boundary - 1) & -boundary
                require(offset == end, 'field offset')
                end += width
            require(size == (end + align - 1) & -align, 'record size')
            layouts[ty] = (size, align, packed, base, *members)
        elif tag == 'func' and fn is None:
            name, *fields = fields
            require(re.fullmatch(r'[A-Za-z_]\w*', name), 'name')
            number, result, arity, *slots = fields
            fn = Function(name, int(number), TYPE_ID[result], int(arity), tuple(TYPE_ID[t] for t in slots), nopoll)
        elif tag == 'block' and fn and block is None:
            number, token = map(int, fields)
            block = Block(number, token)
        elif tag == 'value' and block:
            number, op, ty, *args = fields
            block.values.append((int(number), OP_ID[op], TYPE_ID[ty], *map(int, args)))
        elif tag == 'endblock' and block:
            require(len(fields) == 6, 'terminator')
            block.exit = (FLOW_ID[fields[0]], *map(int, fields[1:]))
            fn.blocks.append(block)
            block = None
        elif tag == 'end' and fn and block is None and not fields:
            functions.append(fn)
            fn = None
        else:
            raise ValueError(line)
    require(fn is None and functions, 'incomplete dump')
    signatures = {f.number: (f.result, f.slots[:f.arity], f.nopoll) for f in functions}
    require(len(signatures) == len(functions), 'duplicate function')
    for f in functions:
        f.verify(signatures, layouts)
    return layouts, functions


def render(module):
    layouts, functions = module
    lines = [('record', ty, *fields) for ty, fields in layouts.items()]
    for f in functions:
        lines.append(('nopoll func' if f.nopoll else 'func', f.name, f.number, TYPES[f.result], f.arity, *(TYPES[t] for t in f.slots)))
        for b in f.blocks:
            lines.append(('block', b.number, b.token))
            for number, op, ty, *args in b.values:
                lines.append(('value', number, OPS[op], TYPES[ty], *args))
            lines.append(('endblock', FLOW[b.exit[0]], *b.exit[1:]))
        lines.append(('end',))
    return ''.join(' '.join(map(str, line)) + '\n' for line in lines)


if __name__ == '__main__':
    try:
        sys.stdout.write(render(parse(sys.stdin.read())))
    except (ValueError, KeyError, IndexError) as exc:
        sys.exit(f'invalid P2 IR: {exc}')

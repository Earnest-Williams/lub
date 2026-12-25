import re
import sys
from dataclasses import dataclass, field

TYPES = {10: 'v256', 0: 'void', 1: 'i32', 2: 'i64', 3: 'i1', 4: 'u8', 5: 'usize', 6: 'bytes', 7: 'const.bytes', 9: 'i8',
         11: 'i16', 12: 'u16', 13: 'u32', 14: 'u64', 15: 'isize', 16: 'f32', 17: 'f64'}
OPS = {150: 'bool.or', 151: 'bool.and', 88: 'bool.join', 89: 'view.alignment_padding', 90: 'result.tag.load', 91: 'stack.check.foreign', 87: 'unwind.error', 80: 'avx.load.chk', 81: 'avx.xor', 82: 'avx.addr.chk', 83: 'avx.store',
       84: 'avx.local', 85: 'system', 86: 'field.init', 70: 'ptr.load', 71: 'ptr.field', 72: 'ptr.index.chk', 73: 'view.index.chk',
       74: 'array.view', 75: 'call.value', 76: 'bitcast', 77: 'zero', 78: 'array.len',
       79: 'view.sub.chk', 153: 'quot.chk', 154: 'rem.chk', 26: 'result.failed', 27: 'result.payload', 28: 'result.tag', 29: 'raise', 30: 'widen',
       31: 'array.make', 32: 'array.index.chk', 33: 'static.addr', 34: 'must.chk', 35: 'nil', 36: 'tag',
       22: 'record.addr', 23: 'func.addr', 24: 'call.indirect',
       20: 'ok.void', 21: 'cast.wrap', 17: 'neg.chk', 18: 'bnot', 19: 'fneg', 15: 'slice.chk', 16: 'static.view', 12: 'string', 13: 'view.len', 14: 'index.chk', 6: 'conv.chk', 7: 'static.load', 8: 'ok', 9: 'error', 10: 'result.switch', 11: 'not',
       4: 'field.load', 5: 'construct', 1: 'load', 2: 'const', 3: 'call', 43: 'add.chk', 45: 'sub.chk',
       42: 'mul.chk', 37: 'fmod.chk', 139: 'fdiv.chk', 38: 'and',
       124: 'or', 126: 'xor', 134: 'shl.chk', 135: 'shr.chk',
       136: 'add.wrap', 137: 'sub.wrap', 138: 'mul.wrap', 130: 'cmp.eq',
       131: 'cmp.ne', 60: 'cmp.lt', 62: 'cmp.gt', 132: 'cmp.le', 133: 'cmp.ge'}
OPS.update({299: 'fadd', 301: 'fsub', 298: 'fmul', 303: 'fdivf', 395: 'ffloordiv', 293: 'ffmod', 386: 'fcmp.oeq', 387: 'fcmp.une', 316: 'fcmp.olt', 318: 'fcmp.ogt', 388: 'fcmp.ole', 389: 'fcmp.oge'})
FLOW = {10: 'stack.check', 11: 'poll', 12: 'store', 13: 'ret',
        14: 'cbr', 15: 'back', 16: 'br', 17: 'static.store', 18: 'cbr.true', 19: 'write.literal', 20: 'next',
        21: 'index.addr', 22: 'index.store', 23: 'leave', 24: 'field.addr', 25: 'field.store', 26: 'drop', 27: 'ptr.addr', 28: 'ptr.store'}


FOREIGN_RESERVE = 4096
ORDERED_EXITS = {10, 11, 12, 17, 19, 21, 22, 24, 25, 27, 28}

TYPES.update({i: f'record.{i}' for i in range(128, 4096)})
VOID_RESULTS = {8192 + i: f'result.void.{i}' for i in range(128, 4096)}
TYPES.update(VOID_RESULTS)
INTEGERS = {1, 2, 4, 5, 9, 11, 12, 13, 14, 15}
SCALARS = INTEGERS | {3, 16, 17}
POINTERS = {}
WRITABLE = set()
CALLBACK_BASE = 20480
CALLBACKS = {}
for record in range(128, 4096):
    WRITABLE.add(12288 + record)
    for offset, prefix in ((12288, 'ptr.'), (16384, 'const.ptr.')):
        POINTERS[offset + record] = record
        TYPES[offset + record] = prefix + str(record)
    CALLBACKS[CALLBACK_BASE + record] = f'callback.{record}'
TYPES.update(CALLBACKS)
VIEWS = {6: 4, 7: 4}
MUTABLE = {6}
for elem in SCALARS - {4}:
    MUTABLE.add(4096 + elem)
    for offset, prefix in ((4096, 'view.'), (4128, 'const.view.')):
        TYPES[offset + elem] = prefix + str(elem)
        VIEWS[offset + elem] = elem
DATA = {24576 + i: f'data.{i}' for i in range(128, 4096)}
TYPES.update(DATA)
TYPE_ID = {v: k for k, v in TYPES.items()}
OP_ID = {v: k for k, v in OPS.items()}
FLOW_ID = {v: k for k, v in FLOW.items()}


def accepts(actual, wanted):
    return actual == wanted or (wanted in VIEWS and wanted not in MUTABLE
                                and VIEWS.get(actual) == VIEWS[wanted])


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


class Layouts(dict):
    def __init__(self):
        super().__init__()
        self.shapes = {}
        self.before = {}

    def shape(self, ty, kind):
        desc = self.shapes.get(ty)
        require(desc and desc[0] == kind, 'type shape')
        return desc[1:]

    def pointer(self, ty):
        if ty in CALLBACKS:
            return ty, 0
        if self.shapes.get(ty, (None,))[0] == 4:
            return self.shape(ty, 4)[0], 1
        if ty in POINTERS:
            return POINTERS[ty], 0 if ty in WRITABLE else 2
        elem, _, flags = self.shape(ty, 1)
        return elem, flags


def field_type(layouts, ty, field_id):
    record = POINTERS.get(ty, ty)
    require(128 <= record < 4096 and record in layouts, 'record type')
    layout = layouts[record]
    index = field_id - layout[3]
    require(0 <= index < len(layout[4:]) // 4, 'field index')
    return layout[4+4*index]


@dataclass
class Block:
    number: int
    token: int
    values: list = field(default_factory=list)
    exit: tuple = ()
    versions: list = field(default_factory=list)
    spans: list = field(default_factory=list)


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
        require(10 not in (self.result, *self.slots[:self.arity]), 'local-only vector')
        for ty in self.slots[:self.arity]:
            if ty in CALLBACKS:
                require(ty in layouts, 'callback type')
            if ty in POINTERS:
                require(POINTERS[ty] in layouts, 'pointer type')
        def kind_of(ty):
            return layouts.shapes.get(ty, (None,))[0]

        def view(ty):
            if ty in VIEWS:
                return VIEWS[ty], 0 if ty in MUTABLE else 2
            elem, _, flags = layouts.shape(ty, 2)
            return elem, flags

        def compatible(actual, wanted):
            return accepts(actual, wanted) or (kind_of(actual) == kind_of(wanted) == 2
                    and view(actual)[0] == view(wanted)[0] and view(wanted)[1] == 2)

        def collection(slot):
            if slot < 0:
                require(slot in layouts, 'static array')
                return layouts[slot][0]
            require(slot in active, 'active collection')
            return self.slots[slot]

        def element(ty):
            return layouts.shape(ty, 3)[0] if kind_of(ty) == 3 else view(ty)[0]

        effect = 0
        live = self.arity
        active = list(range(live))
        entry_live = []
        types = []
        definitions = []

        def writable(n):
            while definitions[n][1] in (4, 32):
                n = definitions[n][3]
                if types[n] in POINTERS:
                    return types[n] in WRITABLE
            _, op, _, a, b = definitions[n]
            if op == 70:
                return layouts.pointer(types[a])[1] == 0
            if op == 14:
                if b < 0:
                    return True
                ty = self.slots[b]
                return b >= self.arity if kind_of(ty) == 3 else view(ty)[1] == 0
            return op == 7 or (op == 1 and a >= self.arity)

        for index, block in enumerate(self.blocks):
            require((block.number, block.token) == (index, effect), 'block parameter')
            entry_live.append(tuple(active))
            stack = []
            span_stack = []
            if block.spans:
                require(len(block.spans) == len(block.values)+1, 'source span count')
            void_statement = False
            for number, op, ty, a, b, token, site in block.values:
                require(not void_statement and (ty != 0 or op in (3, 10, 24, 75, 83, 85, 91)), 'void statement position')
                require(number == len(types) and ty in TYPES and site >= 0, 'definition')
                name = OPS[op]
                require(ty not in DATA or ty in layouts.shapes, 'missing shape')
                ordered = op in (87, 88, 90, 91, 150, 151) or 80 <= op <= 85 or 70 <= op <= 75 or op == 77 or 26 <= op <= 34 or name.endswith('.chk') or op in (1, 20, 22, 24) or 3 <= op <= 10
                require(token == (effect if ordered else -1), 'effect chain')
                effect += ordered
                if op == 91:
                    after = number-block.values[0][0]+1
                    require(ty == b == 0 and a == FOREIGN_RESERVE and after < len(block.values)
                            and block.values[after][1] in (24, 75), 'foreign stack check')
                elif op == 90:
                    after = number-block.values[0][0]+1
                    require(stack and stack[-1] == a and kind_of(types[a]) == 0 and ty == 13 and b == 0
                            and after < len(block.values) and block.values[after][1] == 10, 'result tag load')
                    if block.spans:
                        lo, hi = block.spans[after-1]
                        left, right = span_stack[-1]
                        require(lo <= left <= right <= hi, 'tag operand outside span')
                elif op in (150, 151):
                    require(stack and stack.pop() == a and ty == types[a] == 3 and
                            number+1 < b <= block.values[-1][0] and
                            block.values[b-block.values[0][0]][1:4] == (88, 3, number), 'boolean guard')
                elif op == 88:
                    require(len(stack) >= 2 and stack[-2:] == [a, b] and ty == types[b] == 3 and
                            definitions[a][1] in (150, 151) and definitions[a][4] == number, 'boolean join')
                    del stack[-2:]
                elif op == 87:
                    require(index > 0 and self.blocks[index-1].exit[0] == 16 and block.exit[0] in (12, 13) and
                            len(block.values) == 1 and a == b == 0 and ty == self.result and kind_of(ty) == 0,
                            'unwind entry')
                elif op == 86:
                    require(stack and stack.pop() == a and types[a] == ty and b >= 0, 'field initializer')
                elif op == 85:
                    expected = {-1: (2, 1, 6), -2: (2, 1, 7), -3: (0, 1)}
                    require(not self.nopoll and a in expected and ty == expected[a][0] and
                            b == len(expected[a])-1 and len(stack) >= b and
                            all(compatible(types[v], t) for v, t in zip(stack[-b:], expected[a][1:])), 'system call')
                    del stack[-b:]
                elif op == 84:
                    require(a in active and self.slots[a] == ty == 10 and b == 0, 'vector local')
                elif op in (80, 81, 82, 83):
                    require(len(stack) >= 2 and stack[-2:] == [a, b], 'vector operands')
                    del stack[-2:]
                    if op == 81:
                        require(ty == types[a] == types[b] == 10, 'vector xor')
                    elif op == 83:
                        require(ty == 0 and definitions[a][1] == 82 and types[b] == 10, 'vector store')
                    else:
                        require(types[b] in INTEGERS and (ty == 10 and types[a] in (6, 7) if op == 80
                                else ty == 5 and types[a] == 6), 'vector address')
                elif op == 1:
                    require(a in active and self.slots[a] == ty and ty != 10 and b == 0, 'load')
                elif op == 22:
                    require(a in active and layouts.pointer(ty) == (self.slots[a], 0 if a >= self.arity else 2)
                            and b == 0, 'local address')
                elif op == 23:
                    require(ty in CALLBACKS and ty in layouts and a in signatures and b == 0
                            and layouts[ty] == (signatures[a][0], *signatures[a][1]), 'function address')
                elif op == 2:
                    require(ty in SCALARS and b == 0 and -(1 << 63) <= a < 1 << 63, 'constant')
                elif op == 12:
                    require(ty == 7 and a >= 0 and b >= 0, 'string')
                elif op in (13, 14):
                    require(stack and stack.pop() == a, 'view operand')
                    if op == 13:
                        require(ty == 5 and (types[a] in VIEWS or kind_of(types[a]) == 2) and b == 0, 'length')
                    else:
                        require(element(collection(b)) == ty
                                and types[a] in INTEGERS, 'index')
                elif op == 15:
                    source = collection(a)
                    if kind_of(source) == 3:
                        require(view(ty) == (element(source), 2 if 0 <= a < self.arity else 0), 'array slice')
                    else:
                        require(source == ty, 'slice source')
                    require(len(stack) >= 2 and stack[-1] == b and types[b] in INTEGERS
                            and types[stack[-2]] in INTEGERS, 'slice bounds')
                    del stack[-2:]
                elif op == 16:
                    require(ty in MUTABLE and a >= 0 and layouts.get(-1-a) == (ty, b), 'static view')
                elif op == 89:
                    require(len(stack) >= 2 and stack[-2:] == [a, b] and
                            view(types[a])[0] == 4 and types[b] == ty == 5, 'byte view alignment')
                    del stack[-2:]
                elif op == 79:
                    require(len(stack) >= 3 and stack[-3] == a and stack[-1] == b and types[a] == ty
                            and types[stack[-2]] in INTEGERS and types[b] in INTEGERS, 'view slice')
                    view(ty)
                    del stack[-3:]
                elif op in (70, 71, 74, 76, 78):
                    require(stack and stack.pop() == a and (op == 71 or b == 0), 'projection operand')
                    src = types[a]
                    if op == 76:
                        widths = {4: 1, 9: 1, 11: 2, 12: 2, 1: 4, 13: 4, 16: 4, 2: 8, 5: 8, 14: 8, 15: 8, 17: 8}
                        require(src in widths and widths[src] == widths.get(ty), 'bitcast')
                    elif op == 78:
                        require(ty == 5 and kind_of(src) == 3, 'array length')
                    elif op == 74:
                        array, flags = (src, 0 if writable(a) else 2) if kind_of(src) == 3 else layouts.pointer(src)
                        require(flags in (0, 2) and view(ty) == (layouts.shape(array, 3)[0], flags), 'array view')
                    else:
                        elem, flags = layouts.pointer(src)
                        require(flags in (0, 2) and src not in CALLBACKS, 'nonnull data pointer')
                        if op == 70:
                            require(ty == elem, 'dereference')
                        else:
                            require(layouts.pointer(ty) == (field_type(layouts, elem, b), flags), 'member pointer')
                elif op in (72, 73):
                    require(len(stack) >= 2 and stack[-2:] == [a, b] and types[b] in INTEGERS, 'index operands')
                    if op == 72:
                        array, flags = layouts.pointer(types[a])
                        elem = layouts.shape(array, 3)[0]
                    else:
                        elem, flags = view(types[a])
                    require(flags in (0, 2) and layouts.pointer(ty) == (elem, flags), 'element pointer')
                    del stack[-2:]
                elif op == 77:
                    require(a == b == 0 and ty not in POINTERS and ty not in CALLBACKS and
                            kind_of(ty) not in (0, 5), 'zero')
                elif op in (26, 27, 28, 29, 30, 34):
                    require(stack and stack.pop() == a and b == 0, 'unary operand')
                    src = types[a]
                    if op in (26, 27, 28):
                        payload, mask, _ = layouts.shape(src, 0)
                        if op == 28:
                            require(layouts.shape(ty, 5)[1] == mask, 'tag mask')
                        else:
                            require(ty == (3 if op == 26 else payload), 'result projection')
                    elif op == 29:
                        require(not layouts.shape(src, 5)[1] & ~layouts.shape(ty, 0)[1], 'raised errors')
                    elif op == 30 and (src in VIEWS or kind_of(src) == 2):
                        require(src != ty and compatible(src, ty), 'view widening')
                    elif op == 30 and layouts.shapes.get(src, (None,))[0] == 5:
                        require(src != ty and not layouts.shape(src, 5)[1] & ~layouts.shape(ty, 5)[1], 'widen')
                    else:
                        elem, flags = layouts.pointer(src)
                        target, result = layouts.pointer(ty)
                        require(elem == target and (flags == result + 1 and result in (0, 2) if op == 34
                                else flags != result and not flags & ~result), 'pointer conversion')
                elif op == 31:
                    elem, length, _ = layouts.shape(ty, 3)
                    require(a == 0 and b in (0, length) and 0 <= b <= len(stack)
                            and all(types[v] == elem for v in stack[len(stack)-b:]), 'array constructor')
                    del stack[len(stack)-b:]
                elif op == 32:
                    require(len(stack) >= 2 and stack[-2:] == [a, b] and types[b] in INTEGERS
                            and layouts.shape(types[a], 3)[0] == ty, 'array index')
                    del stack[-2:]
                elif op == 33:
                    require(a >= 0 and b == 0 and layouts.pointer(ty)[1] == 0, 'static address')
                elif op == 35:
                    require(a == b == 0 and layouts.pointer(ty)[1] & 1, 'nullable pointer')
                elif op == 36:
                    require(a > 0 and b == 0 and layouts.shape(ty, 5)[1], 'error value')
                elif op == 20:
                    require(ty in VOID_RESULTS and a == b == 0, 'empty success')
                elif op in (7, 9):
                    require(a >= 0 and b == 0 and (ty in SCALARS or ty in DATA or ty in layouts or ty in POINTERS if op == 7 else
                            a > 0 and (128 <= ty < 4096 or ty in VOID_RESULTS)), 'static or tag')
                elif op == 10:
                    require(len(stack) >= 2 and stack[-1] == a == number-1
                            and definitions[a][1] == 90 and definitions[a][3] == stack[-2], 'switch tag')
                    source = types[stack[-2]]
                    del stack[-2:]
                    payload, mask, _ = layouts.shape(source, 0)
                    require(ty == (source if payload else 0)
                            and not mask & ~layouts.shape(self.result, 0)[1], 'propagation')
                    require(0 < b < index and self.blocks[b].values and self.blocks[b].values[0][1] == 87
                            and tuple(active[:len(entry_live[b])]) == entry_live[b], 'unwind edge')
                elif op in (6, 8, 11, 17, 18, 19, 21):
                    require(stack and stack.pop() == a and b == 0, 'unary operand')
                    if op == 21:
                        require(ty in INTEGERS and types[a] in INTEGERS, 'modular cast')
                    elif op in (17, 18, 19):
                        require(ty == types[a] and ty in ((16, 17) if op == 19 else INTEGERS), 'numeric unary')
                    elif op == 11:
                        require(ty == types[a] == 3, 'boolean')
                    elif op == 8:
                        require(layouts.shape(ty, 0)[0] == types[a], 'success type')
                    else:
                        require(ty < 128 and types[a] < 128 and 3 not in (ty, types[a]), 'conversion')
                elif op == 4:
                    require(stack and stack.pop() == a, 'field operand')
                    require(field_type(layouts, types[a], b) == ty, 'field type')
                elif op in (3, 5, 24, 75):
                    require(0 <= b <= len(stack) and a >= 0, 'arguments')
                    values = stack[len(stack)-b:]
                    args = tuple(types[v] for v in values)
                    del stack[len(stack)-b:]
                    if op in (24, 75):
                        require(number > block.values[0][0] and definitions[number-1][1] == 91,
                                'missing foreign stack check')
                        if op == 75:
                            require(stack and stack.pop() == a, 'callee')
                            sig = types[a]
                        else:
                            require(a < self.arity, 'indirect slot')
                            sig = self.slots[a]
                        require(not self.nopoll and sig in CALLBACKS and sig in layouts
                                and layouts[sig][0] == ty and len(layouts[sig]) == b + 1 and
                                all(compatible(x, y) for x, y in zip(args, layouts[sig][1:])), 'indirect call')
                    elif op == 5:
                        require(128 <= ty < 4096 and ty in layouts and layouts[ty][3] == a and
                                len(layouts[ty][4::4]) == b and all(definitions[v][1] == 86 for v in values)
                                and sorted(definitions[v][4] for v in values) == list(range(a, a+b)) and
                                all(field_type(layouts, ty, definitions[v][4]) == types[v] for v in values),
                                'record fields')
                    else:
                        require(a in signatures and signatures[a][0] == ty and
                                len(signatures[a][1]) == len(args) and
                                all(compatible(x, y) for x, y in zip(args, signatures[a][1])) and
                                (not self.nopoll or signatures[a][2]), 'call signature')
                else:
                    require(len(stack) >= 2 and stack[-2:] == [a, b], 'SSA operands')
                    del stack[-2:]
                    if op in (130, 131) and types[a] not in SCALARS:
                        if layouts.shapes.get(types[a], (None,))[0] == 5:
                            layouts.shape(types[b], 5)
                        else:
                            require(layouts.pointer(types[a])[0] == layouts.pointer(types[b])[0], 'target')
                    else:
                        require(types[a] in SCALARS and types[b] in SCALARS and (op >= 256) == (types[a] in (16, 17)) and
                                (types[a] != 3 or op in (130, 131)) and
                                (op in (134, 135) or types[a] == types[b]), 'operand type')
                    require(ty == (3 if name.startswith(('cmp.', 'fcmp.')) else types[a]), 'result type')
                if block.spans:
                    lo, hi = block.spans[number-block.values[0][0]]
                    require(all(lo <= left and right <= hi for left, right in span_stack[len(stack):]),
                            f'operand outside {name} span in {self.name} value {number}')
                    del span_stack[len(stack):]
                    if ty != 0:
                        span_stack.append((lo, hi))
                void_statement = ty == 0 and op != 91
                if ty != 0:
                    stack.append(number)
                definitions.append((number, op, ty, a, b))
                types.append(ty)
            kind, arg, token, fall, taken, site = block.exit
            require(kind in FLOW and token == effect and site >= 0, 'terminator token')
            require(void_statement == (kind == 20), 'void statement terminator')
            needs_value = kind in (12, 14, 17, 18, 19, 21, 22, 24, 25, 26, 27, 28) or (kind == 13 and self.result != 0)
            require(len(stack) == int(needs_value), 'unused or missing value')
            if block.spans and kind in (21, 24, 27):
                lo, hi = block.spans[-1]
                left, right = span_stack[-1]
                require(lo <= left and right <= hi, 'operand outside destination span')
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
            elif kind == 27:
                require(layouts.pointer(types[-1]) == (arg, 0) and self.blocks[index+1].exit[:2] == (28, arg),
                        'pointer destination')
            elif kind == 28:
                require(self.blocks[index-1].exit[:2] == (27, arg) and arg == types[-1], 'pointer store')
            elif kind == 24:
                require(types[-1] in WRITABLE and field_type(layouts, types[-1], arg) in TYPES
                        and self.blocks[index+1].exit[:2] == (25, arg), 'field destination')
            elif kind == 25:
                require(self.blocks[index-1].exit[:2] == (24, arg)
                        and types[-1] == field_type(layouts, self.blocks[index-1].values[-1][2], arg),
                        'field store')
            elif kind in (21, 22):
                dest = collection(arg)
                require((arg < 0 or arg >= self.arity) if kind_of(dest) == 3 else view(dest)[1] == 0, 'writable collection')
                if kind == 21:
                    require(types[-1] in INTEGERS and self.blocks[index+1].exit[:2] == (22, arg),
                            'checked destination')
                else:
                    require(self.blocks[index-1].exit[:2] == (21, arg)
                            and types[-1] == element(dest), 'indexed store')
            elif kind == 19:
                require(not self.nopoll and arg >= 0 and types[-1] == 1, 'write')
            elif kind == 17:
                require(arg >= 0 and (types[-1] in SCALARS or types[-1] in DATA or types[-1] in POINTERS), 'static store')
            elif kind == 13:
                require(arg == 0 and (self.result == 0 or compatible(types[-1], self.result)), 'return')
            elif kind == 26:
                require(arg == 0 and kind_of(types[-1]) != 0 and block.values[-1][1] in (3, 24, 75, 85), 'discarded call')
            elif kind == 20:
                require(arg == 0, 'next')
            elif kind == 15:
                require(1 <= arg < index and (self.nopoll or self.blocks[index-1].exit[0] == 11)
                        and self.blocks[arg].exit[0] in (14, 18), 'unpolled back edge')
            else:
                require(index < arg < len(self.blocks) and self.blocks[arg].exit[0] not in (22, 25, 28)
                        and (self.nopoll or self.blocks[arg].exit[0] != 15)
                        and (kind not in (14, 18) or types[-1] == 3), 'branch')
            ordered = kind in ORDERED_EXITS
            effect += ordered
            require(fall == (effect if ordered or kind in (14, 18, 20, 23, 26) else -1), 'fallthrough token')
            require(taken == (effect if kind in (14, 15, 16, 18) else -1), 'branch token')
            effect += 1
        require(live == len(self.slots), 'unused slots')
        for block in self.blocks:
            kind, target = block.exit[:2]
            if kind in (14, 15, 16, 18):
                values = self.blocks[target].values
                require(not values or values[0][1] != 87, 'branch into unwind')
                source = entry_live[block.number]
                dest = entry_live[target]
                require((source[:len(dest)] if kind == 16 else source) == dest, 'skipped initialization')
        self.verify_versions(layouts)

    def verify_versions(self, layouts):
        promoted = {i for i, ty in enumerate(self.slots)
                    if ty in SCALARS or ty in POINTERS or ty in CALLBACKS or ty in VIEWS
                    or layouts.shapes.get(ty, (None,))[0] in (1, 2, 4)}

        def operand(op, a, b):
            return b if op == 14 else a if op in (1, 15, 24) else None

        promoted.difference_update(a for b in self.blocks for _, op, _, a, *_ in b.values if op == 22)
        live = [set() for _ in self.blocks]
        live[0].update(promoted.intersection(range(self.arity)))
        changed = True
        while changed:
            changed = False
            for block in reversed(self.blocks):
                n = block.number
                kind, arg, _, fall, taken, _ = block.exit
                inputs = live[n]
                before = len(inputs)
                if kind == 21 and arg in promoted:
                    inputs.add(arg)
                if fall >= 0:
                    inputs.update(live[n+1] - ({arg} if kind == 12 else set()))
                if taken >= 0:
                    inputs.update(live[arg])
                for _, op, _, a, b, *_ in block.values:
                    slot = operand(op, a, b)
                    if slot in promoted:
                        inputs.add(slot)
                    if op == 10 and b:
                        inputs.update(live[b])
                changed |= len(inputs) != before

        next_id = 0
        for block in self.blocks:
            n = block.number
            kind, arg, _, fall, taken, _ = block.exit
            versions = {}
            rows = []
            for slot in sorted(live[n]):
                versions[slot] = next_id
                rows.append(('param', next_id, self.slots[slot], slot))
                next_id += 1
            if kind in (22, 25, 28) or (block.values and block.values[0][1] == 87):
                ty = -block.values[-1][2] if kind in (22, 25, 28) else 0
                rows.append(('param', next_id, ty, -1))
                next_id += 1

            def arguments(target):
                return (target, *(versions[s] for s in sorted(live[target])))

            for v, op, _, a, b, token, _ in block.values:
                slot = operand(op, a, b)
                if slot in promoted:
                    rows.append(('use', v, versions[slot]))
                if op == 10 and b:
                    rows.append(('error', v, next_id))
                    target, *args = arguments(b)
                    rows.append(('unwind', v, target, token, *args, next_id))
                    next_id += 1
            if kind == 21 and arg in promoted:
                rows.append(('base', versions[arg]))
            if kind == 12 and arg in promoted:
                versions[arg] = next_id
                rows.append(('bind', next_id))
                next_id += 1
            if kind in (21, 24, 27):
                rows.append(('address', next_id, -self.blocks[n+1].values[-1][2]))
                rows.append(('fall', *arguments(n+1), next_id))
                next_id += 1
            elif fall >= 0:
                rows.append(('fall', *arguments(n+1)))
            if taken >= 0:
                rows.append(('taken', *arguments(arg)))
            require(block.versions == rows, f'local SSA in block {n}')


def decode(text):
    functions = []
    layouts = Layouts()
    fn = block = None
    for line in text.splitlines():
        tag, *fields = line.split()
        nopoll = tag == 'nopoll'
        if nopoll:
            tag, *fields = fields
            require(tag == 'func', 'attribute')
        if tag == 'shape' and fn is None:
            ty, kind, elem, length, flags = map(int, fields)
            require(ty not in layouts.shapes and elem in TYPES and (
                (kind == 0 and flags == 0 and 0 < length < 2**63 and
                 (ty in VOID_RESULTS if elem == 0 else 128 <= ty < 4096 and ty not in layouts)) or
                (ty in DATA and (
                    (kind == 1 and elem and length == 0 and 0 <= flags <= 3) or
                    (kind == 2 and elem and length == 0 and flags in (0, 2)) or
                    (kind == 4 and elem in CALLBACKS and length == 0 and flags == 1) or
                    (kind == 3 and elem and 0 <= length < 2**31 and flags == 0) or
                    (kind == 5 and elem == flags == 0 and 0 < length < 2**63)))), 'shape')
            layouts.shapes[ty] = kind, elem, length, flags
            layouts.before.setdefault(len(functions), []).append(ty)
        elif tag == 'fixed' and not functions and fn is None:
            number, ty = map(int, fields)
            require(0 <= number < 4096 and -1-number not in layouts and ty in DATA, 'fixed layout')
            layouts[-1-number] = (ty,)
        elif tag == 'array' and not functions and fn is None:
            number, elem, length = map(int, fields)
            require(0 <= number < 4096 and -1-number not in layouts and elem in SCALARS
                    and 0 < length < 2**31, 'array layout')
            layouts[-1-number] = (6 if elem == 4 else 4096 + elem, length)
        elif tag == 'callback' and fn is None:
            number, result, *params = map(int, fields)
            ty = CALLBACK_BASE + number
            require(ty in CALLBACKS and ty not in layouts and result in TYPES
                    and len(params) <= 32 and all(t and t in TYPES for t in params), 'callback signature')
            layouts[ty] = (result, *params)
            layouts.before.setdefault(len(functions), []).append(ty)
        elif tag == 'record' and not functions and fn is None:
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
        elif tag in ('param', 'address', 'error', 'bind', 'base', 'use', 'fall', 'taken', 'unwind') and block and not block.values:
            block.versions.append((tag, *map(int, fields)))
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
    require(fn is None and functions and len(functions) not in layouts.before, 'incomplete dump')
    return layouts, functions


def verify(module):
    layouts, functions = module
    signatures = {f.number: (f.result, f.slots[:f.arity], f.nopoll) for f in functions}
    require(len(signatures) == len(functions), 'duplicate function')
    for f in functions:
        f.verify(signatures, layouts)
    return layouts, functions


def parse(text):
    return verify(decode(text))


def render(module):
    layouts, functions = module
    lines = []
    for ty, fields in layouts.items():
        if ty < 0 and len(fields) == 1:
            lines.append(('fixed', -1-ty, *fields))
        elif ty < 0:
            lines.append(('array', -1-ty, VIEWS[fields[0]], fields[1]))
        elif ty not in CALLBACKS:
            lines.append(('record', ty, *fields))
    for index, f in enumerate(functions):
        for ty in layouts.before.get(index, ()):
            if ty in CALLBACKS:
                lines.append(('callback', ty - CALLBACK_BASE, *layouts[ty]))
            else:
                lines.append(('shape', ty, *layouts.shapes[ty]))
        lines.append(('nopoll func' if f.nopoll else 'func', f.name, f.number, TYPES[f.result], f.arity, *(TYPES[t] for t in f.slots)))
        for b in f.blocks:
            lines.append(('block', b.number, b.token))
            lines.extend(b.versions)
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

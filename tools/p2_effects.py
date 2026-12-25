from collections import deque

from p2_ir import CALLBACK_BASE, CALLBACKS, TYPES, require


UNKNOWN = ('unknown',)
SYSTEM = {-1: ('sys_read', 'read'), -2: ('sys_write', 'write'), -3: ('sys_exit', 'unknown')}


def format_set(effects):
    if 'unknown' in effects:
        return '{unknown}'
    return '{' + ','.join(sorted(effects)) + '}'


def attributes(signature, effects):
    return f' abi=sysv signature={signature} effects={format_set(effects)}'


class Contracts:
    def __init__(self, ir):
        layouts, functions = ir
        types = {fields: ty for ty, fields in layouts.items() if ty in CALLBACKS}
        require(len(types) == sum(ty in CALLBACKS for ty in layouts), 'duplicate callback signature')
        self.signatures = {}
        self.effects = {}
        by_number = {f.number: f for f in functions}
        callers = {number: set() for number in by_number}
        for f in functions:
            sig = (f.result, *f.slots[:f.arity])
            require(sig in types, 'missing function signature')
            self.signatures[f.number] = types[sig]
            local = set()
            for b in f.blocks:
                if b.exit[0] == 19:
                    local.add('write')
                for _, op, ty, a, *_ in b.values:
                    if op == 3:
                        callers[a].add(f.number)
                    elif op == 85:
                        local.add(SYSTEM[a][1])
                    elif op in (24, 75):
                        local.update(UNKNOWN)
                    elif op == 23:
                        target = by_number[a]
                        require(ty == types[(target.result, *target.slots[:target.arity])],
                                'function value signature')
            self.effects[f.number] = local

        pending = deque((fn, effect) for fn, effects in self.effects.items() for effect in effects)
        while pending:
            callee, effect = pending.popleft()
            for caller in callers[callee]:
                if effect not in self.effects[caller]:
                    self.effects[caller].add(effect)
                    pending.append((caller, effect))

    def summaries(self):
        return [f'summary {n} {ty} sysv {format_set(self.effects[n])}' for n, ty in self.signatures.items()]

    def direct(self, fn):
        return attributes(TYPES[self.signatures[fn]], self.effects[fn])

    def annotations(self, functions):
        for f in functions:
            yield self.direct(f.number)
            types = {}
            for block in f.blocks:
                for v, op, ty, a, *_ in block.values:
                    types[v] = ty
                    if op in (3, 23):
                        yield self.direct(a)
                    elif op in (24, 75):
                        sig = f.slots[a] if op == 24 else types[a]
                        yield attributes(TYPES[sig], UNKNOWN)
                    elif op == 85:
                        name, effect = SYSTEM[a]
                        yield attributes(name, (effect,))
                    else:
                        yield ''
                yield attributes('sys_write', ('write',)) if block.exit[0] == 19 else ''


def callback_attributes(row):
    return attributes(TYPES[CALLBACK_BASE + int(row.split()[1])], UNKNOWN)

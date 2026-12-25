import argparse
from itertools import product
from bisect import bisect_right
from dataclasses import dataclass, replace
from math import gcd
import re
import struct
import subprocess
import sys

from p2_declarations import TABLES, declaration, validate
from p2_effects import Contracts, callback_attributes
from p2_ir import INTEGERS, OPS, ORDERED_EXITS, Block, decode, render, require, verify


DIRECTIVES = b'--!dump\n--!sites\n'
BINARY = {32, 37, 38, 42, 43, 45, 60, 62, 72, 73, 79, 80, 81, 82, 83, 88, 89,
          124, 126, 150, 151, 153, 154, *range(130, 140)}
LEFT = BINARY | {4, 6, 8, 10, 11, 13, 14, 17, 18, 19, 21, 26, 27, 28, 29, 30,
                 34, 70, 71, 74, 75, 76, 78, 86, 90}
BRANCH = {14, 15, 16, 18}


def rpo(blocks):
    seen = set()
    result = []
    for root in range(len(blocks)):
        if root in seen:
            continue
        stack = [(root, False)]
        post = []
        while stack:
            n, leaving = stack.pop()
            if leaving:
                post.append(n)
            elif n not in seen:
                seen.add(n)
                stack.append((n, True))
                b = blocks[n]
                for row in b.versions:
                    if row[0] in ('fall', 'taken', 'unwind'):
                        stack.append((row[2 if row[0] == 'unwind' else 1], False))
        result.extend(reversed(post))
    return result


def starts(blocks, order):
    offsets = {}
    values = effects = args = 0
    for n in order:
        b = blocks[n]
        offsets[n] = values, effects, args
        values += len(b.values)
        effects += 1 + sum(v[5] >= 0 for v in b.values) + int(b.exit[0] in ORDERED_EXITS)
        args += sum(r[0] in ('param', 'error', 'address', 'bind') for r in b.versions)
    return offsets


def renumber(fn, order):
    blocks = fn.blocks
    require(sorted(order) == list(range(len(blocks))), 'layout permutation')
    labels = {old: new for new, old in enumerate(order)}
    before = starts(blocks, range(len(blocks)))
    after = starts(blocks, order)
    output = []
    for n in order:
        b = blocks[n]
        require(b.number == n, 'block numbering')
        dv, de, da = (x-y for x, y in zip(after[n], before[n]))

        def token(t):
            require(t >= -1, 'negative effect')
            return -1 if t == -1 else t+de

        versions = []
        for tag, *fields in b.versions:
            if tag in ('fall', 'taken', 'unwind'):
                pos = int(tag == 'unwind')
                if pos:
                    fields[0] += dv
                fields[pos] = labels[fields[pos]]
                arg_start = pos+1
                if tag == 'unwind':
                    fields[arg_start] = token(fields[arg_start])
                    arg_start += 1
                fields[arg_start:] = [v+da for v in fields[arg_start:]]
            elif tag in ('use', 'error'):
                fields[0] += dv
                fields[1] += da
            else:
                fields[0] += da
            versions.append((tag, *fields))
        values = []
        for v, op, ty, a, c, eff, site in b.values:
            if op in LEFT or op >= 256:
                a += dv
            if op in BINARY or op == 15 or op >= 256:
                c += dv
            elif op == 10 and c:
                c = labels[c]
            values.append((v+dv, op, ty, a, c, token(eff), site))
        kind, arg, eff, fall, taken, site = b.exit
        if kind in BRANCH:
            arg = labels[arg]
        end = (kind, arg, token(eff), token(fall), token(taken), site)
        output.append(Block(labels[n], token(b.token), values, end, versions, b.spans))
    return replace(fn, blocks=output)


def float_bits(row, printing):
    fields = row.split()
    if fields[0] != 'value' or fields[2:4] not in (['const', 'f32'], ['const', 'f64']):
        return row
    width = int(fields[3][1:])
    if printing:
        fields[4] = f'0x{int(fields[4]) % (1 << width):0{width//4}x}'
    else:
        require(re.fullmatch('0x[0-9a-f]+', fields[4]) and len(fields[4]) == width//4+2, 'float bits')
        bits = int(fields[4], 16)
        fields[4] = str(bits-(1 << 64) if bits >= 1 << 63 else bits)
    return ' '.join(fields)


@dataclass(frozen=True)
class Guard:
    block: int
    slot: int
    view: int | None
    upper: int
    span: tuple
    interval: tuple | None


def limits64(ty):
    return (0, (1 << 64)-1) if ty in UNSIGNED else (-(1 << 63), (1 << 63)-1)


def iv_constant(row):
    return row[1] == 2 and row[2] in INTEGERS


def growing_polynomial(values, slot):
    positive = set()
    depends = set()
    product = False
    for row in values:
        v, op, _, a, b, *_ = row
        if op == 1 and a == slot:
            depends.add(v)
        elif iv_constant(row) and series_literal(row) >= 0:
            if a:
                positive.add(v)
        elif op == 43:
            if a in depends or b in depends:
                depends.add(v)
            if a in positive or b in positive:
                positive.add(v)
        elif op == 42:
            product = True
            if a in positive and b in positive:
                positive.add(v)
            if (a in depends and (b in positive or b in depends)
                    or b in depends and a in positive):
                depends.add(v)
        else:
            return False
    return product and values[-1][0] in depends


def affine_endpoints(row, terms, endpoints):
    v, op, _, a, b, *_ = row
    if not terms[v]:
        return
    lo, hi, _ = terms[v]
    if lo == hi or op == 1:
        return lo, hi
    if op == 17 and endpoints[a]:
        return tuple(-x for x in endpoints[a])
    if op not in (42, 43, 45) or not endpoints[a] or not endpoints[b]:
        return
    pairs = zip(endpoints[a], endpoints[b])
    if op == 43:
        return tuple(x+y for x, y in pairs)
    if op == 45:
        return tuple(x-y for x, y in pairs)
    if terms[a][0] == terms[a][1] or terms[b][0] == terms[b][1]:
        return tuple(x*y for x, y in pairs)


def cover(values, slot, low, high, floor, ceiling, budget, facts, addressed):
    if len(values) > budget:
        return
    terms, endpoints, varying = {}, {}, {}
    for v, row in values.items():
        _, op, _, a, b, *_ = row
        if op == 1:
            depends = a == slot
        elif op == 2:
            depends = False
        else:
            depends = a in varying or (op != 17 and b in varying)
        if depends:
            varying[v] = row
        else:
            budget -= 1
            terms[v] = term(row, facts, terms, addressed, values)
            fixed = terms[v]
            endpoints[v] = fixed[:2] if fixed and fixed[0] == fixed[1] else None
    last = next(reversed(values))
    if last not in varying:
        return
    pending = [(low, high)]
    minimum, maximum = ceiling, floor
    while pending:
        left, right = pending.pop()
        budget -= len(varying)
        if budget < 0:
            return
        for v, row in varying.items():
            terms[v] = ((left, right, True) if row[1] == 1 else
                        term(row, facts, terms, addressed, values))
            pair = endpoints[v] = affine_endpoints(row, terms, endpoints)
            if pair and not series_fits(row[2], pair):
                endpoints[v] = pair = None
            if pair:
                terms[v] = min(pair), max(pair), terms[v][2]
        result = terms[last]
        if result and result[2] and floor <= result[0] and result[1] <= ceiling:
            minimum = min(minimum, result[0])
            maximum = max(maximum, result[1])
            continue
        if left == right:
            return
        mid = (left+right)//2
        pending.extend([(mid+1, right), (left, mid)])
    return minimum, maximum, budget


def refine_index(index, length, values, terms, facts, addressed):
    work = [index]
    nodes = set()
    loads = []
    nonlinear = False
    while work:
        v = work.pop()
        nodes.add(v)
        row = values[v]
        _, op, _, a, b, *_ = row
        if op == 1:
            if terms[v] and terms[v][2]:
                loads.append(v)
        elif op == 17:
            work.append(a)
        elif op in (42, 43, 45, 139, 153):
            nonlinear |= op in (42, 139, 153)
            work.extend((a, b))
        elif not iv_constant(row):
            return
    if loads and (nonlinear or len(loads) > 1):
        load = min(loads)
        expression = {v: values[v] for v in sorted(nodes)}
        return cover(expression, values[load][3], *terms[load][:2], 0, min(length-1, 2**31-1),
                     8192, facts, addressed)


def interval_recurrence(blocks, head, back, slot, low, high, ascending, facts, addressed, writes):
    budget = 8192
    nonlinear = False
    later = set()
    for block in reversed(blocks[head+1:back+1]):
        n = block.number
        kind, dest, _, fall, taken, *_ = block.exit
        if fall >= 0 and n+1 in later:
            later.add(n)
        if taken >= 0 and head < dest <= back and (dest <= n or dest in later):
            later.add(n)
        if (kind, dest) != (12, slot):
            continue
        values = {row[0]: row for row in block.values}
        loads = {r[3] for r in block.values if r[1] == 1}
        if slot not in loads or (loads-{slot}) & (addressed | writes):
            return False
        for row in block.values:
            if row[1] in (42, 139, 153):
                nonlinear = True
            elif row[1] not in (1, 17, 43, 45) and not iv_constant(row):
                return False
        minimum, maximum = limits64(block.values[-1][2])
        floor = low if ascending or n in later else minimum
        ceiling = high if not ascending or n in later else maximum
        result = cover(values, slot, low, high, floor, ceiling, budget, facts, addressed)
        if not result:
            return False
        budget = result[2]
        later.add(n)
    return nonlinear


def recurrence_steps(blocks, head, back, slot, ascending, start, bound, addressed, writes, facts):
    steps = []
    for b in blocks[head+1:back+1]:
        if b.exit[:2] != (12, slot):
            continue
        _, op, _, a, c, *_ = b.values[-1]
        if ascending and start >= 0 and growing_polynomial(b.values, slot):
            steps.append(1)
            continue
        if op not in (43, 45, 139, 153):
            return
        local = {v[0]: v for v in b.values}
        if local[a][1] != 1 or local[a][3] != slot:
            return
        delta = local[c]
        if op in (139, 153):
            if ascending or bound < 0 or not iv_constant(delta) or series_literal(delta) <= 0:
                return
            steps.append(1)
            continue
        if iv_constant(delta):
            step = series_literal(delta)
        else:
            inputs = {}
            for row in b.values[1:-1]:
                if row[1] == 1 and (row[3] in addressed or row[3] in writes):
                    return
                inputs[row[0]] = term(row, facts, inputs, addressed, local)
                if inputs[row[0]] is None:
                    return
            bounds = inputs[c]
            if bounds[0] == bounds[1] != 0:
                step = bounds[0]
            elif bounds[0] >= 0 or (delta[1] == 1 and ('sign', delta[3], 1) in facts):
                step = 1
            elif bounds[1] <= 0 or (delta[1] == 1 and ('sign', delta[3], -1) in facts):
                step = -1
            else:
                return
        if op == 45:
            step = -step
        if not step or (step > 0) != ascending:
            return
        steps.append(abs(step))
    return steps


def induction(blocks, head, slot, edges, barriers, writes, addressed, facts, terms):
    if writes is None or head in barriers or not edges[head] or min(edges[head]) <= head:
        return
    back = max(edges[head])
    test = blocks[head].values[-1]
    limit = terms.get(test[4])
    if not limit:
        return
    for b in reversed(blocks[:head]):
        if b.exit[:2] == (12, slot):
            seed = terms.get(b.values[-1][0])
            if not seed:
                return
            break
        if edges[b.number] or b.number in barriers or b.exit[3] < 0:
            return
    else:
        return
    ascending = test[1] in (60, 132)
    start, bound = (seed[0], limit[1]) if ascending else (seed[1], limit[0])
    steps = recurrence_steps(blocks, head, back, slot, ascending, start, bound, addressed, writes, facts)
    if not steps:
        low, high = (start, bound) if ascending else (bound, start)
        low += test[1] == 62
        high -= test[1] == 60
        if low <= high and interval_recurrence(blocks, head, back, slot, low, high, ascending,
                                               facts, addressed, writes):
            return low, high
        return
    stride = gcd(*steps) if seed[0] == seed[1] else 1
    stop = bound + {60: 0, 62: 0, 132: 1, 133: -1}[test[1]]
    sequence = range(start, stop, stride if ascending else -stride)
    if sequence:
        return min(start, sequence[-1]), max(start, sequence[-1])


def loop_writes(blocks, head, back, edges, barriers):
    writes = set()
    for b in blocks[head+1:back+1]:
        preds = edges[b.number]
        if b.number in barriers or any(p < head or p > back for p in preds):
            return None
        if b.exit[0] == 12:
            writes.add(b.exit[1])
    return writes


def remember(facts, key, value):
    if len(facts) < 16:
        facts.setdefault(key, value)


def forget(facts, writes):
    for key, value in list(facts.items()):
        if key[0] == 'guard':
            inputs = value.slot, value.view
        elif key[0] == 'area':
            inputs = key[1:4]
        elif key[0] in ('sign', 'lower', 'upper'):
            inputs = (key[1],)
        else:
            inputs = key[1:3]
        if writes.intersection(inputs):
            del facts[key]


def meet(incoming):
    if not incoming:
        return {}
    facts = incoming[0].copy()
    for other in incoming[1:]:
        for key in list(facts):
            if key not in other:
                del facts[key]
            elif key[0] == 'access':
                lo, hi, _ = facts[key]
                start, stop, _ = other[key]
                facts[key] = min(lo, start), max(hi, stop), True
    return facts




def usize_local(row, addressed):
    return row[1:3] == (1, 5) and row[3] not in addressed


def rectangle(index, slot, values, addressed, facts):
    add = values[index]
    if add[1:3] != (43, 5):
        return
    product, column = values[add[3]], values[add[4]]
    if product[1] != 42 or not usize_local(column, addressed):
        return
    row, pitch = values[product[3]], values[product[4]]
    if not usize_local(row, addressed) or not usize_local(pitch, addressed):
        return
    if ('less', column[3], pitch[3]) not in facts:
        return
    for key, witness in facts.items():
        if key[:2] == ('area', slot) and key[3] == pitch[3] and ('less', row[3], key[2]) in facts:
            return witness


def comparison_edge(facts, test, values, addressed, truth, terms, span):
    op = test[1]
    if op not in (60, 62, 132, 133):
        return
    left, right = values[test[3]], values[test[4]]
    if not truth:
        op = {60: 133, 62: 132, 132: 62, 133: 60}[op]
    if (left[1] == 1 and left[2] in INTEGERS and left[3] not in addressed
            and right[1] == 2 and right[3] == 0):
        remember(facts, ('sign', left[3], 1 if op in (62, 133) else -1), True)
    strict = int(op in (60, 62))
    for target, source, upper in ((left, right, op in (60, 132)), (right, left, op in (62, 133))):
        if upper and target[1] == 42 and source[1] == 13:
            rows, pitch = values[target[3]], values[target[4]]
            dest = values[source[3]]
            if (dest[1] == 1 and dest[3] not in addressed
                    and usize_local(rows, addressed) and usize_local(pitch, addressed)):
                remember(facts, ('area', dest[3], rows[3], pitch[3], target[0]), span)
        slot = target[3]
        if target[1] != 1 or target[2] not in INTEGERS or slot in addressed:
            continue
        if upper and target[2] == 5:
            if source[1] == 13:
                view = values[source[3]]
                if view[1] == 1 and view[3] not in addressed:
                    remember(facts, ('length', slot, view[3]), span)
            elif usize_local(source, addressed) and strict:
                remember(facts, ('less', slot, source[3]), span)
                for key in list(facts):
                    if key[:2] == ('length', source[3]):
                        remember(facts, ('within', slot, key[2]), span)
        bounds = terms.get(source[0])
        if bounds:
            minimum, maximum = limits64(target[2])
            if upper and minimum <= bounds[1]-strict < maximum:
                remember(facts, ('upper', slot, test[0]), bounds[1]-strict)
            if not upper and minimum < bounds[0]+strict <= maximum:
                remember(facts, ('lower', slot, test[0]), bounds[0]+strict)


def term(row, facts, terms, addressed, values):
    _, op, ty, a, b, *_ = row
    if iv_constant(row):
        return series_literal(row), series_literal(row), False
    if op == 1 and ty in INTEGERS and a not in addressed:
        low, high = limits64(ty)
        varying = False
        for key, value in facts.items():
            if isinstance(value, Guard) and value.slot == a and value.interval:
                varying = True
                low = max(low, value.interval[0])
                high = min(high, value.interval[1])
            elif key[:2] == ('lower', a):
                low = max(low, value)
            elif key[:2] == ('upper', a):
                high = min(high, value)
        if low <= high:
            return low, high, varying
        return
    if op == 17 and terms.get(a) and ty not in (4, 5, 12, 13, 14):
        low, high, varying = terms[a]
        if low != -(1 << 63):
            return -high, -low, varying
        return
    if op not in (43, 45, 42, 139, 153) or not terms.get(a) or not terms.get(b):
        return
    low, high, lhs = terms[a]
    start, stop, rhs = terms[b]
    minimum, maximum = limits64(ty)
    if op in (43, 45):
        if op == 45:
            start, stop = -stop, -start
        lo, hi = max(minimum, low+start), min(maximum, high+stop)
    else:
        operands = {start, stop}
        if op != 42:
            operands.update(y for y in (-1, 1) if start <= y <= stop)
            operands.discard(0)
        if not operands:
            return
        results = [series_operation(op, x, y) for x in (low, high) for y in operands]
        lo, hi = min(results), max(results)
        if lo < minimum or hi > maximum:
            return
        if op == 42 and values[a][1] == values[b][1] == 1 and values[a][3] == values[b][3]:
            lo = max(lo, 0)
    if lo <= hi:
        return lo, hi, lhs or rhs


UNSIGNED = {4, 5, 12, 13, 14}


def series_literal(row):
    return row[3] % (1 << 64) if row[2] in UNSIGNED else row[3]


@dataclass(frozen=True)
class Counter:
    seed: tuple
    step: int
    advanced: bool
    stride: int | None = None
    shift: tuple = (0, 0)


def series_counter(blocks, head, back, current, edges, barriers, addressed, slot, terms, facts):
    if slot in addressed:
        return
    for block in reversed(blocks[:head]):
        if block.exit[:2] == (12, slot):
            initial = terms.get(block.values[-1][0])
            if not initial:
                return
            seed = initial[:2]
            break
        if edges[block.number] or block.number in barriers or block.exit[3] < 0:
            return
    else:
        return
    stores = [b for b in blocks[head+1:back+1] if b.exit[:2] == (12, slot)]
    if not stores:
        return Counter(seed, 0, False)
    if len(stores) != 1:
        return
    store = stores[0]
    if len(store.values) != 3:
        return
    load, delta, update = store.values
    if load[1] != 1 or load[3] != slot or delta[1] not in (1, 2) or update[1] not in (43, 45):
        return
    stride = None
    shift = (0, 0)
    if delta[1] == 2:
        step = series_literal(delta)
    else:
        if delta[3] in addressed or any(b.exit[:2] == (12, delta[3]) for b in blocks[head+1:back+1]):
            return
        bounds = term(delta, facts, {}, addressed, {})
        if not bounds:
            return
        low, high = bounds[:2]
        if low == high:
            step = low
        elif low < 0 < high:
            return
        else:
            stride = delta[3]
            step = -1 if high <= 0 else 1
            shift = tuple(sorted((abs(low), abs(high))))
    if not step or any(p < store.number for p in edges[head]):
        return
    for b in blocks[head+1:store.number]:
        if b.exit[4] >= 0 and store.number < b.exit[1] <= back:
            return
    return Counter(seed, step if update[1] == 43 else -step, store.number < current, stride, shift)


def series_operation(op, x, y):
    if op == 43:
        return x+y
    if op == 45:
        return x-y
    if op == 42:
        return x*y
    if op == 139:
        return x//y
    return (-1 if x*y < 0 else 1)*(abs(x)//abs(y))


def series_fits(ty, pair):
    if ty in UNSIGNED:
        return min(pair) >= 0 and max(pair) < 1 << 64
    return min(pair) >= -(1 << 63) and max(pair) < 1 << 63


def series_index(blocks, current, edges, barriers, addressed, values, index, length, terms, facts):
    if values[index][1] == 2:
        return
    for head in range(current-1, 0, -1):
        if head not in barriers and any(p >= current for p in edges[head]):
            break
    else:
        return
    header = blocks[head]
    back = max(edges[head])
    if (header.exit[0] != 14 or header.exit[1] <= back or len(header.values) != 3
            or min(edges[head]) <= head):
        return
    load, end, test = header.values
    if (load[1] != 1 or load[2] not in INTEGERS or end[1] not in (1, 2)
            or test[1] not in (60, 62, 132, 133)):
        return
    if any(n in barriers or any(p < head or p >= n for p in edges[n])
           for n in range(head+1, back+1)):
        return
    counters = {}

    def counter(slot):
        if slot not in counters:
            counters[slot] = series_counter(blocks, head, back, current, edges, barriers, addressed, slot, terms, facts)
        return counters[slot]

    driver = counter(load[3])
    if not driver or not driver.step or (driver.step > 0) != (test[1] in (60, 132)):
        return
    stride = driver.step
    start = driver.seed[0 if stride > 0 else 1]
    if end[1] == 2:
        bound = series_literal(end)
    else:
        limits = terms.get(end[0])
        if stride > 0:
            bound = (1 << (64 if load[2] in UNSIGNED else 63))-1
            if limits:
                bound = limits[1]
        else:
            bound = 0 if load[2] in UNSIGNED else -(1 << {1: 31, 9: 7, 11: 15}.get(load[2], 63))
            if limits:
                bound = limits[0]
    distance = bound-start if stride > 0 else start-bound
    distance -= test[1] in (60, 62)
    if distance < 0:
        return
    last = distance//abs(stride)
    pending = [index]
    nodes = set()
    while pending:
        v = pending.pop()
        nodes.add(v)
        _, op, _, a, b, *_ = values[v]
        if op == 17:
            pending.append(a)
        elif op in (42, 43, 45, 139, 153):
            pending.extend((a, b))
        elif op not in (1, 2):
            return
    loads = {values[v][3] for v in nodes if values[v][1] == 1}
    for slot in loads:
        source = counter(slot)
        if not source or (source.step and source.stride != driver.stride):
            return
    if not any(counters[slot].step for slot in loads):
        return
    shifts = (0,)
    if any(c.advanced and c.stride is not None for c in counters.values()):
        shifts = driver.shift
    seeds = [sorted(set(c.seed)) for c in counters.values()]
    choices = len(shifts) << sum(len(seed) == 2 for seed in seeds)
    if choices > 64 or choices*len(nodes) > 8192:
        return
    if choices > 1:
        for v in nodes:
            _, op, _, a, b, *_ = values[v]
            if op in (139, 153) or (op == 42 and values[a][1] != 2 and values[b][1] != 2):
                return
    results = []
    for shift, *starts in product(shifts, *seeds):
        bounds = series_bounds(values, index, length, nodes, counters, last, shift, dict(zip(counters, starts)))
        if not bounds:
            return
        results.extend(bounds)
    return min(results), max(results)


def series_bounds(values, index, length, nodes, counters, last, shift, starts):
    ends = {}
    affine = set()
    for v in sorted(nodes):
        row = values[v]
        _, op, ty, a, b, *_ = row
        linear = True
        if op == 1:
            source = counters[a]
            initial = starts[a]
            if source.advanced:
                initial += source.step if source.stride is None else source.step*shift
            pair = initial, initial+source.step*last
        elif op == 2:
            pair = (series_literal(row),)*2
        elif op == 17:
            if ty in UNSIGNED:
                return
            pair = tuple(-x for x in ends[a])
            linear = a in affine
        else:
            left, right = ends[a], ends[b]
            if op in (139, 153) and min(right) <= 0 <= max(right):
                return
            linear = (a in affine and b in affine and
                      (op in (43, 45) or (op == 42 and (left[0] == left[1] or right[0] == right[1]))))
            if linear:
                pair = tuple(series_operation(op, x, y) for x, y in zip(left, right))
            else:
                corners = [series_operation(op, x, y) for x in left for y in right]
                pair = min(corners), max(corners)
                linear = pair[0] == pair[1]
        if not series_fits(ty, pair):
            return
        ends[v] = pair
        if linear:
            affine.add(v)
    lo, hi = sorted(ends[index])
    if 0 <= lo <= hi < min(length, 1 << 31):
        return lo, hi


def check_log(layouts, functions):
    def extent(slot):
        if slot < 0:
            entry = layouts[slot]
            if len(entry) == 2:
                return entry[1]
            ty = entry[0]
        else:
            ty = fn.slots[slot]
        shape = layouts.shapes.get(ty)
        return shape[2] if shape and shape[0] == 3 else 0

    def prove(op, index, length, span):
        operand = values[index]
        if operand[1] == 38:
            operand = values[operand[4]]
            op += 256
        if operand[1] == 2 and 0 <= operand[3] < length:
            return fn.number, op, *span, operand[3], length

    def access(op, index, slot, span):
        size = extent(slot)
        fixed = prove(op, index, size, span)
        if fixed or conditional:
            return fixed
        _, source, _, arg, *_ = values[index]
        if not size and slot in addressed:
            return
        if not size and slot >= 0:
            witness = rectangle(index, slot, values, addressed, facts)
            if witness:
                return fn.number, op+512, *span, *witness
        interval = terms[index]
        if interval and interval[2] and 0 <= interval[0] <= interval[1] < min(size, 2**31):
            return fn.number, op+1280, *span, *interval[:2]
        if size:
            refined = refine_index(index, size, values, terms, facts, addressed)
            if refined:
                return fn.number, op+1280, *span, *refined[:2]
            series = series_index(fn.blocks, n, edges, barriers, addressed, values, index, size, terms, facts)
            if series:
                return fn.number, op+1280, *span, *series
        if source == 1 and arg not in addressed:
            key = 'access', slot, arg, None
            for fact, guard in facts.items():
                if fact == ('within', arg, slot):
                    return fn.number, op+512, *span, *guard
                if isinstance(guard, Guard) and not guard.interval and guard.slot == arg:
                    if guard.view == slot or 0 < guard.upper <= size:
                        return fn.number, op+512, *span, *guard.span
        elif source == 2 and not size and arg >= 0:
            key = 'access', slot, None, arg
        else:
            return
        if key in facts:
            lo, hi, joined = facts[key]
            return fn.number, op+(1024 if joined else 768), *span, lo, hi
        remember(facts, key, (*span, False))

    for fn in functions:
        addressed = {a for b in fn.blocks for _, op, _, a, *_ in b.values if op == 22}
        terms = {}
        edges = [[] for _ in fn.blocks]
        incoming = [[] for _ in fn.blocks]
        barriers = set()
        for block in fn.blocks:
            for row in block.versions:
                if row[0] == 'taken':
                    edges[row[1]].append(block.number)
                elif row[0] == 'unwind':
                    barriers.add(row[2])
        for block in fn.blocks:
            n = block.number
            facts = meet(incoming[n])
            backs = [p for p in edges[n] if p >= n]
            writes = None
            if backs and n not in barriers:
                writes = loop_writes(fn.blocks, n, max(backs), edges, barriers)
            if writes is not None:
                forget(facts, writes)
            elif backs or n in barriers:
                facts.clear()
            conditional = False
            values = {row[0]: row for row in block.values}
            for row, span in zip(block.values, block.spans):
                number, op, _, a, b, _, _ = row
                conditional |= op in (150, 151)
                if not conditional:
                    terms[number] = term(row, facts, terms, addressed, values)
                if op == 14:
                    yield access(op, a, b, span)
                elif op in (32, 72):
                    ty = values[a][2]
                    if op == 72:
                        ty = layouts.pointer(ty)[0]
                    yield prove(op, b, layouts.shape(ty, 3)[1], span)
                else:
                    yield None
            kind, slot = block.exit[:2]
            yield access(kind, block.values[-1][0], slot, block.spans[-1]) if kind == 21 else None
            if block.exit[4] >= 0 and slot > n:
                taken = facts.copy()
                if kind in (14, 18) and not conditional:
                    comparison_edge(taken, block.values[-1], values, addressed, kind == 18, terms, block.spans[-2])
                    comparison_edge(facts, block.values[-1], values, addressed, kind == 14, terms, block.spans[-2])
                incoming[slot].append(taken)
            if kind == 12:
                forget(facts, {slot})
            if kind == 14 and not conditional and block.values[-1][1] in (60, 62, 132, 133):
                left, right = (values[v] for v in block.values[-1][3:5])
                if left[1] == 1 and left[3] not in addressed:
                    view, upper = None, 0
                    if right[1] == 13 and values[right[3]][1] == 1:
                        view = values[right[3]][3]
                    elif right[1] == 2:
                        upper = right[3]
                    elif right[1] == 78:
                        upper = layouts.shape(values[right[3]][2], 3)[1]
                    interval = induction(fn.blocks, n, left[3], edges, barriers, writes, addressed, facts, terms)
                    if interval or (left[2] == 5 and block.values[-1][1] == 60):
                        remember(facts, ('guard', n), Guard(n, left[3], view, upper, block.spans[-2], interval))
            if block.exit[3] >= 0:
                incoming[n+1].append(facts)


def ordered_checks(layouts, functions, orders):
    entries = check_log(layouts, functions)
    for fn, order in zip(functions, orders):
        blocks = [[next(entries) for _ in b.spans] for b in fn.blocks]
        for n in order:
            yield from blocks[n]


def debug_checks(image):
    require(len(image) >= 64 and image.startswith(b'\x7fELF\x02\x01'), 'ELF64 header')
    table, = struct.unpack_from('<Q', image, 40)
    width, count, strings = struct.unpack_from('<HHH', image, 58)
    require(width == 64 and 0 < strings < count and table+count*width <= len(image), 'section table')
    names, size = struct.unpack_from('<QQ', image, table+strings*width+24)
    require(names+size <= len(image), 'section names')
    records = None
    for i in range(count):
        name, kind, flags, _, offset, length = struct.unpack_from('<IIQQQQ', image, table+i*width)
        if image.startswith(b'.debug_lub_checks\0', names+name, names+size):
            require(records is None and kind == 1 and flags == 0 and offset+length <= len(image), 'check section')
            data = image[offset:offset+length]
            tag, _, payload = data.partition(b'\0')
            require(payload and len(payload) % 24 == 0, 'check log format')
            records = list(struct.iter_unpack('<6I', payload))
            maximum = max(row[1] for row in records)
            version = b'bounds-v3' if maximum >= 1024 else b'bounds-v2' if maximum >= 512 else b'fixed-index-v1'
            require(tag == version, 'check log version')
    return records or []


def verify_checks(image, ir, delta):
    expected = [(fn, op, lo+delta, hi+delta,
                 bound+delta if 512 <= op < 1280 else bound, length+delta if 512 <= op < 1280 else length)
                for fn, op, lo, hi, bound, length in filter(None, check_log(*ir))]
    require(debug_checks(image) == expected, 'native check log')


@dataclass
class Module:
    header: str
    size: int
    lines: list
    ends: dict
    ir: tuple
    declarations: tuple

    def position(self, offset):
        require(0 <= offset <= self.size, 'source offset')
        line = bisect_right(self.lines, offset)
        return f'{line}:{offset-self.lines[line-1]+1}'

    def offset(self, position):
        line, col = map(int, position.split(':'))
        require(1 <= line <= len(self.lines), 'source line')
        result = self.lines[line-1]+col-1
        require(self.position(result) == position, 'source column')
        return result

    def print(self):
        require(re.fullmatch(r'module x86_64-(linux|eidolon) profile (scalar|avx2)', self.header), 'target or profile')
        layouts, functions = self.ir
        if self.header.endswith(' scalar'):
            require(all(10 not in (*f.slots, f.result) and
                        all(v[2] != 10 and not 80 <= v[1] <= 84 for b in f.blocks for v in b.values)
                        for f in functions), 'vector under scalar profile')
        orders = [rpo(f.blocks) for f in functions]
        ordered = [renumber(f, order) for f, order in zip(functions, orders)]
        out = [self.header, 'lines ' + ' '.join(map(str, [self.size, *self.lines]))]
        declarations = validate(self.ir, self.declarations)
        permutations = iter(orders)
        annotations = Contracts(self.ir).annotations(ordered)
        checks = ordered_checks(layouts, functions, orders)
        ranges = iter(span for f in ordered for b in f.blocks for span in b.spans)
        edges = {}
        block = split = 0
        for row in render((layouts, ordered)).splitlines():
            if row.startswith('block '):
                block = int(row.split()[1])
                split = 0
                edges.clear()
            if row.startswith('unwind '):
                _, number, target, token, *args = row.split()
                edges[number] = (target, token, args)
                continue
            if declarations and not row.startswith(('fixed ', 'array ', 'record ')):
                out.extend(declarations)
                declarations = []
            entry = None
            if row.startswith(('value ', 'endblock ')):
                entry = next(checks)
                body, site = float_bits(row, True).rsplit(' ', 1)
                start = int(site)
                lo, hi = next(ranges)
                annotation = next(annotations)
                location = (f' site {self.position(start)}-{self.position(self.ends[start])}'
                            f' span {self.position(lo)}-{self.position(hi)}')
                fields = body.split()
                if fields[0] == 'value' and fields[2] == 'result.tag.load':
                    union = fields[4]
                if fields[0] == 'value' and fields[2] == 'result.switch':
                    _, number, _, ty, tag, _, token = fields
                    target, error_token, args = edges.pop(number)
                    split += 1
                    resume = f'{block}.{split}'
                    success = f' {union}' if ty != 'void' else ''
                    parameters = f' {number} {ty}' if success else ''
                    out.append(f'switch.u32 {number} {tag} {token} zero {resume} {token}{success}'
                               f' nonzero {target}.0 {error_token} {" ".join(args)}{location}')
                    out.append(f'continuation {resume} {int(token)+1}{parameters}')
                    continue
                row = f'{body}{annotation}{location}'
            elif row.startswith('callback '):
                row += callback_attributes(row)
            elif row.startswith(('func ', 'nopoll func ')):
                row += next(annotations)
            out.append(row)
            if entry:
                _, code, lo, hi, bound, length = entry
                op = code % 256
                name = 'index.addr' if op == 21 else OPS[op]
                if code >= 1280:
                    proof = f'bounds-v3 reason induction [{bound},{length}]'
                elif code >= 1024:
                    proof = f'bounds-v3 reason join {self.position(bound)}-{self.position(length)}'
                elif code >= 512:
                    reason = 'guard' if code < 768 else 'prior'
                    proof = f'bounds-v2 reason {reason} {self.position(bound)}-{self.position(length)}'
                else:
                    reason = 'mask' if code >= 256 else 'constant'
                    proof = f'fixed-index-v1 reason {reason} {bound} < extent {length}'
                out.append(f'check-log {name} span {self.position(lo)}-{self.position(hi)} pass {proof}')
            if row.startswith(('func ', 'nopoll func ')):
                out.append('layout ' + ' '.join(map(str, next(permutations))))
        return '\n'.join(out)+'\n'


def attach_spans(functions, ranges):
    offset = 0
    for function in functions:
        for block in function.blocks:
            limit = offset+len(block.values)+1
            block.spans = ranges[offset:limit]
            offset = limit
    require(offset == len(ranges), 'source span count')


def read(text):
    rows = iter(text.splitlines())
    header = next(rows, '')
    tag, size, *lines = next(rows, '').split()
    module = Module(header, int(size), list(map(int, lines)), {}, (), ())
    require(tag == 'lines' and 0 <= module.size < 1048576 and module.lines[0] == 0
            and module.lines[-1] <= module.size and sorted(set(module.lines)) == module.lines, 'line map')
    native = []
    ranges = []
    orders = []
    declarations = []
    errors = {}
    for row in rows:
        if row.startswith(('block ', 'endblock ')) or row == 'end':
            require(not errors, 'missing result switch')
        if row.startswith('error '):
            number = row.split()[1]
            require(number not in errors, 'duplicate edge-bound error tag')
            native.append(row)
            errors[number] = len(native)
            native.append('')
            continue
        if row.startswith('switch.u32 '):
            switch, position = row.split(' site ', 1)
            success, failure = switch.split(' nonzero ', 1)
            _, number, tag, token, zero, resume, resume_token, *payload = success.split()
            target, error_token, *args = failure.split()
            require(zero == 'zero' and target.endswith('.0') and token == resume_token, 'switch successors')
            continuation = next(rows, '').split()
            require(continuation[:3] == ['continuation', resume, str(int(token)+1)], 'switch continuation')
            if payload:
                require(len(payload) == 1 and len(continuation) == 5 and continuation[3] == number,
                        'switch payload parameter')
                ty = continuation[4]
            else:
                require(len(continuation) == 3, 'void switch continuation')
                ty = 'void'
            require(args and number in errors, 'missing edge-bound error tag')
            native[errors.pop(number)] = f'unwind {number} {target[:-2]} {error_token} {" ".join(args)}'
            row = f'value {number} result.switch {ty} {tag} {target[:-2]} {token} site {position}'
        if row.startswith('check-log '):
            continue
        if row.partition(' ')[0] in TABLES:
            declarations.append(declaration(row))
            continue
        if row.startswith('layout '):
            orders.append(list(map(int, row.split()[1:])))
            continue
        if row.startswith(('func ', 'nopoll func ', 'callback ')):
            row = row.partition(' abi=')[0]
        if row.startswith(('value ', 'endblock ')):
            body, span = row.split(' span ')
            body, site = body.split(' site ')
            start, end = map(module.offset, site.split('-'))
            lo, hi = map(module.offset, span.split('-'))
            require(lo <= start <= end <= hi, 'site outside expression span')
            ranges.append((lo, hi))
            require((start < end or start == end == module.size)
                    and module.ends.setdefault(start, end) == end, 'token range')
            body = body.partition(' abi=')[0]
            row = f'{float_bits(body, False)} {start}'
        native.append(row)
    require(not errors, 'missing result switch')
    previous = 0
    for start, end in sorted(module.ends.items()):
        require(start >= previous, 'overlapping token ranges')
        previous = end
    layouts, functions = decode('\n'.join(native))
    attach_spans(functions, ranges)
    require(len(orders) == len(functions), 'layout count')
    restored = []
    for f, order in zip(functions, orders):
        require(sorted(order) == list(range(len(f.blocks))), 'layout permutation')
        restored.append(renumber(f, sorted(range(len(order)), key=order.__getitem__)))
    module.declarations = tuple(declarations)
    module.ir = verify((layouts, restored))
    require(module.print() == text, 'noncanonical module')
    return module


def emit(compiler, source):
    require(source.startswith(b'--!lub\n'), 'expected --!lub with LF')
    data = source[:7]+DIRECTIVES+source[7:]
    result = subprocess.run([compiler], input=data, capture_output=True, timeout=30)
    require(result.returncode == 0 and result.stdout.startswith(b'\x7fELF'), result.stderr[-400:])
    header, sites, body = result.stderr.decode().split('\n', 2)
    tag, *numbers = sites.split()
    require(tag == 'sites' and len(numbers) % 2 == 0, 'missing lexer sites')
    delta = len(DIRECTIVES)
    ends = {int(a)-delta: int(b)-delta for a, b in zip(numbers[::2], numbers[1::2])}
    lines = [0, *(i+1 for i, byte in enumerate(source) if byte == 10)]
    adjusted = []
    ranges = []
    limits = set(ends.values())
    declarations = []
    summaries = []
    for row in body.splitlines():
        if row.startswith('summary '):
            summaries.append(row)
            continue
        if row.partition(' ')[0] in TABLES:
            declarations.append(declaration(row))
            continue
        if row.startswith(('value ', 'endblock ')):
            prefix, site, lo, hi = row.rsplit(' ', 3)
            site, lo = int(site)-delta, int(lo)-delta
            hi = ends[site] if hi == '-1' else int(hi)-delta
            require(lo in ends and hi in limits and lo <= site <= ends[site] <= hi, 'lexer span')
            ranges.append((lo, hi))
            row = f'{prefix} {site}'
        adjusted.append(row)
    ir = decode('\n'.join(adjusted))
    attach_spans(ir[1], ranges)
    module = Module(header, len(source), lines, ends, verify(ir), tuple(declarations))
    verify_checks(result.stdout, module.ir, delta)
    require(Contracts(module.ir).summaries() == summaries, 'native call summaries')
    require(render(read(module.print()).ir) == render(module.ir), 'module round trip')
    return module


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('--check-elf', help='compare check logs with an ELF compiled from the original source')
    cli.add_argument('--compiler', help='emit from Lub source instead of verifying a module')
    args = cli.parse_args()
    try:
        data = sys.stdin.buffer.read()
        module = emit(args.compiler, data) if args.compiler else read(data.decode())
        if args.check_elf:
            with open(args.check_elf, 'rb') as binary:
                verify_checks(binary.read(), module.ir, 0)
        sys.stdout.buffer.write(module.print().encode())
    except (ValueError, KeyError, IndexError, RecursionError, OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(f'invalid P2 module: {exc}')

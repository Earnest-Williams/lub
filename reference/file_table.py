"""Executable scalar reference for the Lub file-table fixture.

Rows are (optional byte-string extension, signed i64 size). Python's unbounded
integers model exact accumulation. None represents a missing extension.
"""
from collections import Counter

I64_MIN = -(1 << 63)
I64_MAX = (1 << 63) - 1


def checked_i64(value):
    if not I64_MIN <= value <= I64_MAX:
        raise OverflowError("sum outside i64")
    return value


def group_files(rows):
    """Return extension, size sum, row count and present extension count."""
    groups = {}
    for extension, size in rows:
        total, count = groups.get(extension, (0, 0))
        groups[extension] = (total + size, count + 1)
    return [(ext, checked_i64(total), count, count if ext is not None else 0)
            for ext, (total, count) in groups.items()]


def totals_by_extension(rows):
    present = (row for row in rows if row[0] is not None)
    groups = sorted(group_files(present), key=lambda group: group[1], reverse=True)
    return [(ext, total) for ext, total, _, _ in groups]


def join_files(left, right, *, left_join=False, max_pairs):
    """Join repeatable row sequences. Return ordinary-tier row positions.

    max_pairs bounds the materialised result. The host owns scratch memory.
    """
    if max_pairs < 0:
        raise ValueError("negative output capacity")
    counts = Counter(row for row in right if row[0] is not None)
    required = sum(max(counts[row], int(left_join)) for row in left)
    if required > max_pairs:
        raise BufferError(required)

    positions = {}
    for j, key in enumerate(right, 1):
        if key[0] is not None:
            positions.setdefault(key, []).append(j)
    pairs = []
    for i, key in enumerate(left, 1):
        matches = positions.get(key)
        if matches:
            pairs.extend((i, j) for j in matches)
        elif left_join:
            pairs.append((i, None))
    return pairs

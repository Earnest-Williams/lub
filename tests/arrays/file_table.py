"""Check the scalar file-table reference against the arrays spec fixture.

Run directly (python3 tests/arrays/file_table.py) or through unittest.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from reference.file_table import I64_MAX, group_files, join_files, totals_by_extension

N = 1 << 53
LEFT = [(b"x", N), (b"", 1), (b"x", N+1), (None, 2), (b"x", N), (None, 3)]
RIGHT = [(b"x", N), (b"x", N+1), (b"x", N), (None, 2), (b"x", N)]


class FileTableTests(unittest.TestCase):
    def test_group_and_filter(self):
        self.assertEqual(group_files(LEFT), [
            (b"x", 3*N+1, 3, 3), (b"", 1, 1, 1), (None, 5, 2, 0)])
        self.assertEqual(totals_by_extension(LEFT), [(b"x", 3*N+1), (b"", 1)])

    def test_sum_checks_final_total(self):
        rows = [(b"x", I64_MAX), (b"x", 1)]
        with self.assertRaises(OverflowError):
            group_files(rows)
        self.assertEqual(group_files(rows + [(b"x", -1)]), [(b"x", I64_MAX, 3, 3)])

    def test_join_order_and_budget(self):
        inner = [(1,1), (1,3), (1,5), (3,2), (5,1), (5,3), (5,5)]
        outer = inner[:3] + [(2,None), (3,2), (4,None)] + inner[4:] + [(6,None)]
        for left_join, expected in [(False, inner), (True, outer)]:
            capacity = len(expected)
            with self.assertRaises(BufferError) as failure:
                join_files(LEFT, RIGHT, left_join=left_join, max_pairs=capacity-1)
            self.assertEqual(failure.exception.args, (capacity,))
            self.assertEqual(join_files(LEFT, RIGHT, left_join=left_join,
                                        max_pairs=capacity), expected)

    def test_zero_pairs(self):
        self.assertEqual(join_files([(None, 0)], [(None, 0)], max_pairs=0), [])
        self.assertEqual(join_files([], RIGHT, left_join=True, max_pairs=0), [])


if __name__ == "__main__":
    unittest.main()

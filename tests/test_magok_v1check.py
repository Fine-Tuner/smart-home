"""Magok-specific automatic inputs of the winter v1 check (docs/magok-v1check-protocol.md)."""
import unittest

from airlab import magok_v1check as v
from airlab.magok_data import Unit


def unit(block, dong, line, floor=5, area=84.9):
    return Unit(block, dong, f"{floor}{line:02d}", floor, line, area)


class ScopeTests(unittest.TestCase):
    def test_only_the_two_v1_plans(self):
        self.assertTrue(v.in_scope(59.9))
        self.assertTrue(v.in_scope(84.97))
        self.assertFalse(v.in_scope(49.9))
        self.assertFalse(v.in_scope(114.9))


class EndUnitTests(unittest.TestCase):
    def test_first_and_last_line_of_each_building(self):
        us = [unit("MG02", "0201", line) for line in (1, 2, 3, 4)] + [unit("MG02", "0202", line) for line in (3, 4, 5)]
        self.assertEqual(v.end_units(us).tolist(), [True, False, False, True, True, False, True])

    def test_every_floor_of_an_end_line(self):
        us = [unit("MG03", "0301", line, floor) for floor in (1, 2) for line in (1, 2, 3)]
        self.assertEqual(v.end_units(us).tolist(), [True, False, True] * 2)

    def test_same_dong_code_in_two_complexes_is_two_buildings(self):
        us = [unit("MG02", "0101", 1), unit("MG02", "0101", 2), unit("MG14", "0101", 2), unit("MG14", "0101", 3)]
        self.assertEqual(v.end_units(us).tolist(), [True, True, True, True])


if __name__ == "__main__":
    unittest.main()

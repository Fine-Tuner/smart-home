"""Selection and verdict rules of the Magok neighbour check (docs/magok-neighbour-protocol.md), on a toy building."""
import unittest
from types import SimpleNamespace

import numpy as np

from airlab import magok_neighbour as mn
from airlab.magok_data import Unit

AREA = 84.9


def toy(t_floor=6, floors=12):
    """Two lines of one building; the unit on t_floor of line 1 is not heated, everything else uses 20 kWh/m2."""
    units, pos, gid, win = [], [], [], []
    for line in (1, 2):
        for f in range(1, floors + 1):
            units.append(Unit("MG02", "0201", f"{f}{line:02d}", f, line, AREA))
            pos.append("low_ground" if f == 1 else "top" if f == floors else "mid")
            gid.append(line - 1)
            win.append(0.0 if (line, f) == (1, t_floor) else 20.0 * AREA / 1000)
    return dict(data=SimpleNamespace(units=units), pos=np.array(pos, dtype=object), gid=np.array(gid),
                area=np.full(len(units), AREA), win_obs=np.array(win))


class SelectTests(unittest.TestCase):
    def test_exposed_units_and_their_controls(self):
        S = toy()
        sel = mn.select(S)
        floor = {e["kind"]: S["data"].units[e["i"]].floor for e in sel["exposed"]}
        self.assertEqual(floor, {"above": 5, "below": 7})  # the unheated unit is above floor 5, below floor 7
        ctrl = {e["kind"]: sorted(S["data"].units[j].floor for j in e["controls"]) for e in sel["exposed"]}
        self.assertEqual(ctrl, {"above": [2, 3, 4, 8], "below": [4, 8, 9, 10]})  # +-3 floors, not next to T
        self.assertEqual(sel["t"], [5])

    def test_same_floor_of_the_building_is_left_out(self):
        S = toy()
        sel = mn.select(S)
        used = {j for e in sel["exposed"] for j in [e["i"], *e["controls"]]}
        line2_floor6 = next(i for i, u in enumerate(S["data"].units) if u.line == 2 and u.floor == 6)
        self.assertNotIn(line2_floor6, used)

    def test_too_few_controls_drops_the_unit(self):
        S = toy(t_floor=3, floors=5)  # floors 2 and 4 exposed; mid floors 2-4 only, so no controls remain
        sel = mn.select(S)
        self.assertEqual(sel["exposed"], [])
        self.assertEqual(sel["dropped"], 2)


class VerdictTests(unittest.TestCase):
    def model(self, above, below):
        return {"metrics": {k: {"r": dict(p5=lo, median=(lo + hi) / 2, p95=hi)}
                            for k, (lo, hi) in (("above", above), ("below", below))}}

    def test_overlap_rules(self):
        m = self.model((1.1, 1.3), (1.0, 1.2))
        self.assertEqual(mn.verdict(m, {"above": {"r_90": [1.15, 1.25]}, "below": {"r_90": [1.1, 1.3]}})["result"],
                         "맞음")
        self.assertEqual(mn.verdict(m, {"above": {"r_90": [1.15, 1.25]}, "below": {"r_90": [1.3, 1.5]}})["result"],
                         "모델 과소")
        self.assertEqual(mn.verdict(m, {"above": {"r_90": [0.9, 1.05]}, "below": {"r_90": [1.3, 1.5]}})["result"],
                         "모델 과대")  # mixed counts as model high (protocol: conservative)


if __name__ == "__main__":
    unittest.main()

"""Low-floor variants: the stack and conduction inputs add exactly the intended steady-state loss.

Checked on a mid unit. In a lowest unit the model returns about 90% of an added air-node loss as metered heat,
because the unit above is assumed to track our heated layer and gives part of it back through the ceiling slab.
"""
import unittest

import numpy as np

from airlab import apt_rc as rc
from airlab import magok_lowfloor as lf
from tests.test_apt_rc import params, still_cold


def steady_watts(env, position, p, w, **kw):
    r = rc.simulate(env, position, p, w, **kw)
    return r.heat_kwh_m2[:, -2] * 1000 / 24 * env.area


class LowFloorTests(unittest.TestCase):
    def test_stack_loss_zero_when_warm_and_grows_faster_than_linear(self):
        s = lf.stack_loss(np.array([25.0, 21.5, 11.5, 1.5]))
        self.assertEqual(s[0], 0.0)
        self.assertEqual(s[1], 0.0)
        self.assertAlmostEqual(s[3] / s[2], 2.0 ** (1 + lf.STACK_N), places=6)

    def test_stack_input_adds_its_loss_in_steady_state(self):
        env, w = rc.LH84, still_cold(t_out=1.5)
        base = steady_watts(env, "mid", params(), w)
        theta = 0.5
        q_h = -theta * lf.stack_loss(w.t_out)[None, :]
        extra = steady_watts(env, "mid", params(), w, q_int_h=q_h) - base
        expected = theta * rc.RHO_CP_AIR * env.area * rc.CEILING_H / 3600 * 20.0
        self.assertAlmostEqual(extra[0] / expected, 1.0, delta=0.03)

    def test_conduction_theta_scales_air_node_ua(self):
        env, w = rc.LH59, still_cold(t_out=1.5)
        g_out = rc.build(env, "mid", params())[2][0]
        ua = sum(g_out[rc._idx(z, "air")] for z in range(len(rc.ZONE_FRAC)))
        per_theta = ua / (rc.RHO_CP_AIR * env.area * rc.CEILING_H / 3600)
        base = steady_watts(env, "mid", params(), w)
        extra = steady_watts(env, "mid", params(ach=0.5 + 0.2 * per_theta), w) - base
        self.assertAlmostEqual(extra[0] / (0.2 * ua * 20.0), 1.0, delta=0.03)


if __name__ == "__main__":
    unittest.main()

"""Window states of model-spec-v1.1 §10 (spec_v1.draw_building, cool_v1.draw_building, the window card)."""
import json
import unittest
from pathlib import Path

import numpy as np

from airlab import cool_v1 as cv
from airlab import spec_v1 as s
from webapp import cards

ART = Path(__file__).resolve().parents[1] / "artifacts"

# sums over seeded draws recorded before §10 was implemented (2026-12-11): the v1.0 path must not move
GOLDEN = {
    (1990, False, False): [19.048039079261, 23.460887673943, 2.654435748771, 2.084262707608, 13.230246627503,
                           12.325433450629],
    (1990, True, False): [8.705580546896, 23.460887673943, 2.654435748771, 2.084262707608, 13.230246627503,
                          6.188928331446],
    (2003, True, True): [9.854736985119, 23.509342926355, 2.308200649485, 1.20059357358, 12.356592272962,
                         6.70682468291],
    (2020, False, False): [4.608703231805, 6.774206685012, 0.843857933671, 1.107332257893, 4.002906413964,
                           2.705863428876],
}


def _sums(home):
    rng = np.random.default_rng([7, home.year])
    bs = [s.draw_building(rng, home) for _ in range(5)]
    rng = np.random.default_rng([8, home.year])
    cb = [cv.draw_building(rng, home) for _ in range(3)]
    return [round(sum(b[k] for b in bs), 12) for k in ("u_win_dir", "u_win_ind", "u_wall_dir", "infiltration")] + \
        [round(sum(b["bal_u"] for b in cb), 12), round(sum(b["u_win_dir"] for b in cb), 12)]


class V10Preserved(unittest.TestCase):
    def test_default_path_bit_identical(self):
        for (year, wr, ext), want in GOLDEN.items():
            self.assertEqual(_sums(s.Home(84.0, year, "mid", extended=ext, window_replaced=wr)), want)

    def test_default_draw_has_no_v11_keys(self):
        b = s.draw_building(np.random.default_rng(0), s.Home(84.0, 1990, "mid", extended=False))
        self.assertNotIn("win_state", b)


class V11States(unittest.TestCase):
    def draw(self, state, year=1990, ext=False, area=84.0, seed=1):
        return s.draw_building(np.random.default_rng(seed), s.Home(area, year, "mid", extended=ext,
                                                                    window_state=state))

    def test_original_keeps_the_v10_values(self):
        v1 = s.draw_building(np.random.default_rng(1), s.Home(84.0, 1990, "mid", extended=False))
        b = self.draw("original")
        for k in v1:
            self.assertEqual(b[k], v1[k], k)
        self.assertEqual(b["win_state"], "original")

    def test_full_and_balcony(self):
        f, bal = self.draw("full"), self.draw("balcony")
        self.assertEqual(f["u_win_dir"], f["u_win_new"])
        self.assertEqual(f["u_win_ind"], min(f["u_win_ind0"], f["u_win_new"]))
        self.assertEqual(bal["u_win_dir"], bal["u_win_dir0"])  # outer window untouched
        self.assertEqual(bal["u_win_ind"], f["u_win_ind"])  # paired draws: same balcony-side value
        self.assertGreater(f["u_win_dir0"], 3.3)  # 1990 original window range 3.4-4.7

    def test_extended_home(self):
        f, bal = self.draw("full", ext=True), self.draw("balcony", ext=True)
        self.assertEqual(f["u_win_ind"], f["u_win_ind0"])  # as the card: inner only for unextended
        self.assertEqual(bal["win_state"], "full")

    def test_unknown_mix(self):
        for area, (p0, p1, p2) in ((84.0, s.WINDOW_UNKNOWN[1990][84]), (59.0, s.WINDOW_UNKNOWN[1990][59])):
            rng = np.random.default_rng(5)
            home = s.Home(area, 1990, "mid", extended=False, window_state="unknown")
            states = [s.draw_building(rng, home)["win_state"] for _ in range(4000)]
            for st, p in zip(s.WINDOW_STATES, (p0, p1, p2)):
                self.assertAlmostEqual(states.count(st) / 4000, p, delta=0.03)
        self.assertEqual(self.draw("unknown", year=2003)["win_state"], "original")
        self.assertEqual(self.draw("unknown", year=2015)["win_state"], "original")

    def test_bad_state(self):
        with self.assertRaises(ValueError):
            self.draw("half")

    def test_cooling_balcony_glass(self):
        for state, changed in (("original", False), ("balcony", True), ("full", True)):
            home = s.Home(84.0, 1990, "mid", extended=False, window_state=state)
            b = cv.draw_building(np.random.default_rng(2), home)
            ref = cv.draw_building(np.random.default_rng(2), s.Home(84.0, 1990, "mid", extended=False,
                                                                    window_state="original"))
            if changed:
                self.assertEqual(b["bal_u"], min(ref["bal_u"], b["u_win_new"]))
            else:
                self.assertEqual(b["bal_u"], ref["bal_u"])


@unittest.skipUnless((ART / "answer-cards-v1.json").exists(), "run airlab.answers_v1 first")
class CardWording(unittest.TestCase):
    def test_balcony_start_reads_rest(self):
        old = next(o for o in json.loads((ART / "answer-cards-v1.json").read_text()) if o["home"]["year"] == 1990)
        out = old | {"cards": old["cards"] | {"windows": old["cards"]["windows"] | {"start": "balcony"}}}
        vm = cards.heat_cards(out)
        win = next(c for c in vm["cards"] if c["id"] == "windows")
        self.assertTrue(win["answer"].startswith("나머지 창도"))
        self.assertNotIn("원래 창일 때", win["stat"]["note"])
        self.assertEqual(next(r for r in vm["ranking"] if r["anchor"] == "windows")["name"], "나머지 창 교체")
        self.assertTrue(all("원래 창일 때" not in t["detail"] for t in vm["tips"]))


class CardCompute(unittest.TestCase):
    """The v1.1 card runs from the household's own state to "full" (small n: applicability and sign only)."""

    def test_applicability_by_state(self):
        from airlab import answers_v1 as av
        w = s.weather(180.0)
        got = {}
        for st in ("unknown", "balcony", "full"):
            home = s.Home(84.0, 1990, "mid", extended=False, window_state=st)
            got[st] = av._compute(home, s.Household(), 12, 0, w)["cards"]["windows"]
        self.assertTrue(got["unknown"]["applicable"] and got["unknown"]["start"] == "unknown")
        self.assertLess(got["unknown"]["effect"]["median"], 0)
        self.assertTrue(got["balcony"]["applicable"] and got["balcony"]["start"] == "balcony")
        self.assertLess(got["unknown"]["effect"]["median"], got["balcony"]["effect"]["median"])  # rest saves less
        self.assertFalse(got["full"]["applicable"])


if __name__ == "__main__":
    unittest.main()


class LegacyReplaced(unittest.TestCase):
    def test_replaced_mixes_full_and_balcony(self):
        for area, plan in ((84.0, 84), (59.0, 59)):
            _, full, part = s.WINDOW_UNKNOWN[1990][plan]
            rng = np.random.default_rng(9)
            home = s.Home(area, 2003, "mid", extended=False, window_state="replaced")
            states = [s.draw_building(rng, home)["win_state"] for _ in range(3000)]
            self.assertEqual(states.count("original"), 0)
            self.assertAlmostEqual(states.count("full") / 3000, full / (full + part), delta=0.03)

"""Input rules of the Seoul district-heating comparison (docs/seoul-dh-protocol.md)."""
import datetime as dt
import unittest

from airlab import seoul_dh as sd


def months(per_unit_won: float, q=(7, 89, 281, 312, 276, 118, 41), base=1.0e6):
    return {ym: {"hheat": qq, "heat": base + per_unit_won * qq} for ym, qq in zip(sd.MONTHS, q)}


class UnitTests(unittest.TestCase):
    def test_gcal_priced_complex(self):
        u = sd.unit_of(months(128_600))  # Magok complex 2: 128.6k won per unit
        self.assertEqual(u["unit"], "G")
        self.assertAlmostEqual(u["r"], 128_600 / sd.GCAL_WON, places=3)

    def test_mcal_priced_complex(self):
        self.assertEqual(sd.unit_of(months(125.0, q=(7e3, 89e3, 281e3, 312e3, 276e3, 118e3, 41e3)))["unit"], "M")

    def test_summer_months_ignored(self):
        # summer electricity months share the raw file; only 2024-10..2025-04 decide the unit
        m = months(128_600)
        base = sd.unit_of(m)
        m.update({ym: {"hheat": 1, "heat": 9e9} for ym in ("202506", "202507", "202508", "202509")})
        self.assertEqual(sd.unit_of(m), base)

    def test_out_of_band_and_too_few_months(self):
        self.assertIsNone(sd.unit_of(months(40_000))["unit"])
        self.assertIsNone(sd.unit_of(months(128_600, q=(0, 0, 0, 312, 276, 118, 0)))["unit"])


class EraTests(unittest.TestCase):
    def test_boundaries(self):
        self.assertIsNone(sd.era_of(dt.date(1987, 6, 30)))
        self.assertEqual(sd.era_of(dt.date(1987, 7, 1)), 1990)
        self.assertEqual(sd.era_of(dt.date(2008, 7, 31)), 2003)
        self.assertEqual(sd.era_of(dt.date(2008, 8, 1)), 2009)
        self.assertEqual(sd.era_of(dt.date(2013, 9, 1)), 2015)
        self.assertEqual(sd.group_of(2012), "2009-12")
        self.assertEqual(sd.group_of(2020), "2015+")


class CompositionTests(unittest.TestCase):
    def test_weights(self):
        kapt = {"k-전용면적별세대현황(60㎡이하)": "100", "k-전용면적별세대현황(60㎡~85㎡이하)": "100",
                "k-85㎡~135㎡이하": "0", "k-135㎡초과": "0", "k-복도유형": "계단식"}
        title = {"title": [{"hhldCnt": "100", "grndFlrCnt": "10", "pmsDay": "19950301"},
                           {"hhldCnt": "100", "grndFlrCnt": "10", "pmsDay": "19950301"},
                           {"hhldCnt": "0", "grndFlrCnt": "2", "pmsDay": ""}]}
        c = sd.composition(kapt, title)
        self.assertEqual(c["era"], 1990)
        self.assertEqual(c["floors"], 10)
        self.assertAlmostEqual(sum(c["weights"].values()), 1.0)
        top = sum(w for (p, q, e), w in c["weights"].items() if q == "top")
        self.assertAlmostEqual(top, 0.1)
        end = sum(w for (p, q, e), w in c["weights"].items() if e)
        self.assertAlmostEqual(end, 0.5)
        p59 = sum(w for (p, q, e), w in c["weights"].items() if p == 59.0)
        self.assertAlmostEqual(p59, 59 / (59 + 84))


if __name__ == "__main__":
    unittest.main()

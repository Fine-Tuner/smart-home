"""Rules of the cost-based Seoul comparison (docs/seoul-dh-cost-protocol.md)."""
import unittest

from airlab import seoul_dh as sd
from airlab import seoul_dh_cost as sc


class SupplierTests(unittest.TestCase):
    def test_address_rule(self):
        self.assertEqual(sc.supplier("양천구", "목동"), "SEC")
        self.assertEqual(sc.supplier("노원구", "상계동", "임대"), "SEC_RENT")
        self.assertEqual(sc.supplier("강동구", "고덕동"), "NARAE")
        self.assertEqual(sc.supplier("송파구", "장지동"), "NARAE")
        self.assertEqual(sc.supplier("구로구", "항동"), "GS")
        self.assertEqual(sc.supplier("구로구", "고척동"), "SEC")
        self.assertEqual(sc.supplier("강남구", "대치동"), "KDHC")
        self.assertEqual(sc.supplier("송파구", "잠실동", "임대"), "KDHC")  # rental rate only for SEC


class CostTests(unittest.TestCase):
    def test_fixed_part_is_unit_free(self):
        # the same complex reported in m3 instead of Gcal: same fixed part a, slope scaled
        gcal = (7, 89, 281, 312, 276, 118, 41)
        m3 = [x * 55 for x in gcal]
        mk = lambda qs: {ym: {"hheat": q, "heat": 2.0e6 + 126_000 * g}  # noqa: E731
                         for ym, q, g in zip(sd.MONTHS, qs, gcal)}
        a1, a2 = sc.fixed_part(mk(gcal))["a"], sc.fixed_part(mk(m3))["a"]
        self.assertAlmostEqual(a1, 2.0e6, delta=1.0)
        self.assertAlmostEqual(a2, 2.0e6, delta=1.0)

    def test_q_cost_and_interval(self):
        # 1,000 Gcal of variable charge at the KDHC single price incl. VAT over 50,000 m2 -> 23.26 kWh/m2
        jan_feb_var = 1000 * 123_552
        q = sc.q_cost(jan_feb_var / 2 + 1e6, jan_feb_var / 2 + 1e6, 1e6, 50_000, "KDHC")
        self.assertAlmostEqual(q["q"], 1000 * 1163 / 50_000, places=6)
        self.assertLess(q["lo"], q["q"])
        self.assertGreater(q["hi"], q["q"])

    def test_metering_class(self):
        self.assertEqual(sc.metering({"unit": "G", "r": 1.0}), "heat")
        self.assertEqual(sc.metering({"unit": None, "r": 0.018}), "flow")
        self.assertEqual(sc.metering({"unit": None, "r": 0.3}), "other")
        self.assertEqual(sc.metering({"unit": None, "why": "2 months"}), "other")


if __name__ == "__main__":
    unittest.main()

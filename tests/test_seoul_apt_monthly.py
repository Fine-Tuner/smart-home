import unittest

import numpy as np

from airlab import seoul_apt_monthly as sm

DAYS = np.array([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31], float)
HDD = np.array([600, 500, 350, 150, 40, 5, 0, 0, 20, 150, 350, 550], float)


def unit(code, a, b, era="2010-14"):
    return {"code": code, "y": a * DAYS + b * HDD, "annual": float((a * DAYS + b * HDD).sum()),
            "cat": {"era": era, "corridor": "계단식", "kind": "아파트", "tenure": "분양", "gu": "강남구"},
            "num": {n: 0.0 for n in sm.NUMS}}


class ParseTest(unittest.TestCase):
    def test_basis_location(self):
        resp = {"body": {"item": {"bjdCode": "1171010900", "kaptAddr": "서울특별시 송파구 장지동 857 단지"}}}
        self.assertEqual(sm.basis_location(resp), ("11710", "10900", "0857", "0000"))
        self.assertIsNone(sm.basis_location({"body": {"item": {"bjdCode": "1171010900", "kaptAddr": "서울 송파구"}}}))
        self.assertIsNone(sm.basis_location({"body": {}}))

    def test_gas_month_total(self):
        one = {"body": {"items": {"item": {"useQty": "100"}}}}
        two = {"body": {"items": {"item": [{"useQty": 100}, {"useQty": "50"}]}}}
        self.assertEqual(sm.gas_month_total(one), 100.0)
        self.assertEqual(sm.gas_month_total(two), 150.0)
        self.assertIsNone(sm.gas_month_total({"body": {"items": ""}}))


class SharedJibunTest(unittest.TestCase):
    def test_flags_complexes_on_same_parcel(self):
        def basis(code, addr):
            return {"kaptCode": code, "response": {"body": {"item": {"bjdCode": "1153011100", "kaptAddr": addr}}}}
        kapt = [{"k-아파트코드": c, "주소(시군구)": "구로구", "주소(읍면동)": "천왕동", "나머지주소": r}
                for c, r in (("A", ""), ("B", ""), ("C", "27"), ("D", "5"))]
        shared = sm.shared_jibun_codes([basis("A", "서울 구로구 천왕동 27"), basis("B", "서울 구로구 천왕동 99")], kapt)
        self.assertEqual(shared, {"A", "C"})


class SignatureTest(unittest.TestCase):
    def test_fit_signature_recovers(self):
        a, b, r2 = sm.fit_signature(0.1 * DAYS + 0.02 * HDD, DAYS, HDD)
        self.assertAlmostEqual(a, 0.1)
        self.assertAlmostEqual(b, 0.02)
        self.assertAlmostEqual(r2, 1.0)

    def test_two_bills_exact_on_noise_free_data(self):
        rng = np.random.default_rng(0)
        units = [unit(str(i), rng.uniform(0.05, 0.15), rng.uniform(0.01, 0.04)) for i in range(60)]
        a = np.array([sm.fit_signature(u["y"], DAYS, HDD)[0] for u in units])
        b = np.array([sm.fit_signature(u["y"], DAYS, HDD)[1] for u in units])
        res = sm.staged(units, a, b, DAYS, HDD, repeats=1)
        self.assertLess(res["S3"]["monthly_rmse"], 1e-9)
        self.assertLess(res["S2"]["total_median_rel_err"], res["S0"]["total_median_rel_err"])


if __name__ == "__main__":
    unittest.main()

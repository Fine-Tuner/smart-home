import unittest

import numpy as np

from airlab import seoul_apt as sa


def kapt(name, gu="강남구", dong="개포동", rest=""):
    return {"k-아파트명": name, "주소(시군구)": gu, "주소(읍면동)": dong, "나머지주소": rest}


def energy(name, bobn, bubn="0000", gu="강남구", dong="개포동"):
    return {"sggNm": gu, "bjdongNm": dong,
            "complex": {"orgBldNm": name, "bobn": bobn, "bubn": bubn, "bldrgstPk": name}, "rows": []}


class JoinTest(unittest.TestCase):
    def test_parse_jibun(self):
        self.assertEqual(sa.parse_jibun("857"), (857, None))
        self.assertEqual(sa.parse_jibun("12-3"), (12, 3))
        self.assertEqual(sa.parse_jibun("산 5-1"), (5, 1))
        self.assertIsNone(sa.parse_jibun("우리유앤미아파트"))

    def test_jibun_match_first(self):
        k = [kapt("다른이름", rest="652"), kapt("개포우성3차", rest="우성")]
        m = sa.join([energy("개포우성3차", "0652")], k)[0]
        self.assertEqual(m.method, "jibun")
        self.assertEqual(m.kapt["k-아파트명"], "다른이름")

    def test_name_fallback_and_ambiguity(self):
        k = [kapt("SH대치1단지", rest="")]
        self.assertEqual(sa.join([energy("SH대치1단지 아파트", "0012")], k)[0].method, "name")
        k2 = [kapt("래미안", rest=""), kapt("래미안", rest="")]
        self.assertEqual(sa.join([energy("래미안", "0001")], k2)[0].method, "none")

    def test_other_dong_not_matched(self):
        k = [kapt("A", dong="대치동", rest="1")]
        self.assertEqual(sa.join([energy("A", "0001")], k)[0].method, "none")

    def test_era_bins(self):
        self.assertEqual(sa.era(1985), "~1989")
        self.assertEqual(sa.era(2006), "2006-09")
        self.assertIsNone(sa.era(2021))


class ModelTest(unittest.TestCase):
    def test_group_folds_keep_groups_together(self):
        groups = np.array(["a", "a", "b", "c", "c", "d"])
        folds = sa.group_folds(groups, 2, 0)
        for f in folds:
            for g in set(groups[f]):
                self.assertTrue(set(np.where(groups == g)[0]) <= set(f))

    def test_ridge_recovers_category_effect(self):
        rng = np.random.default_rng(0)
        ds = sa.Dataset()
        y = []
        for i in range(400):
            h = ["개별난방", "지역난방"][i % 2]
            a = sa.AREA_SECTIONS[i % 3]
            ds.group.append(str(i))
            ds.cat["heating"].append(h)
            ds.cat["area"].append(a)
            y.append(100 + (30 if h == "지역난방" else 0) + rng.normal(0, 1))
        y = np.asarray(y)
        cv = sa.cross_validate(ds, y, "M1", repeats=1)
        self.assertGreater(cv["r2"]["mean"], 0.95)
        self.assertLess(sa.cross_validate(ds, y, "M0", repeats=1)["r2"]["mean"], 0.01)


if __name__ == "__main__":
    unittest.main()

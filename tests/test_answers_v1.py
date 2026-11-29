"""Answer cards v1: every card is produced, applicability follows the home, and the wording renders."""
import unittest

from airlab import answers_v1 as a
from airlab import spec_v1 as s


class AnswerCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = s.weather()

    def test_new_mid_unit_cards(self):
        out = a.compute(s.Home(84.0, 2009, "mid"), s.Household(closed_rooms=0), n=4, w=self.w)
        c = out["cards"]
        self.assertTrue(c["ventilation"]["applicable"])
        self.assertFalse(c["windows"]["applicable"])  # 2009 windows are already the replacement grade
        self.assertLess(c["setpoint"]["alone"]["median"], c["setpoint"]["building"]["median"])
        self.assertGreater(c["compare"]["vs_mid"]["top"]["median"], 1.0)
        self.assertIn("설정온도 1도", a.render(out))

    def test_old_unit_has_windows_but_no_ventilation(self):
        out = a.compute(s.Home(59.0, 1990, "top", extended=False), s.Household(), n=4, w=self.w)
        c = out["cards"]
        self.assertFalse(c["ventilation"]["applicable"])
        self.assertTrue(c["windows"]["applicable"])
        self.assertLess(c["windows"]["effect"]["median"], 0)


if __name__ == "__main__":
    unittest.main()

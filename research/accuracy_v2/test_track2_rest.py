import unittest
from .track2_rest import compare


class Track2Tests(unittest.TestCase):
    def test_boundaries_and_authority(self):
        for p in (".59",".41"):
            r = compare(p,".50","OPENER",7)
            self.assertTrue(r["high_neither"])
            self.assertFalse(r["action_authority"] or r["prospective_credit"])
            self.assertFalse(compare(p,".50",6,7)["high_neither"])
        self.assertFalse(compare(".54",".50",7,7)["high_neither"])

    def test_invalid(self):
        for p,h in ((".62",7),(".539999",7),(".59",None),(".59",0),(".59",True),(.59,7)):
            with self.assertRaises(ValueError):
                compare(p,".50",h,7)

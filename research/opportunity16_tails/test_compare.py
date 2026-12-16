import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import pandas as pd
import compare as c


class Comparison(unittest.TestCase):
    def test_held_branch(self):
        with patch.dict(os.environ,{'GITHUB_REF':'refs/heads/main'}):
            self.assertRaises(ValueError,c.main)

    def test_separate_original_mask(self):
        d=pd.DataFrame(dict(before_over_n=[0,2,4],before_n=[4]*3,after_over_n=[1,4,3],after_n=[4]*3))
        self.assertEqual(list(c.old_tail(d)),[True,False,True])
        self.assertEqual(list(c.old_tail(d,'after')),[False,True,False])

    def test_no_future_fit(self):
        d=pd.DataFrame(dict(event=['e']*609,player_id=['x']*609,market=['carries']*609,
                  line=[9.5]*609,actual=[0]*609,before_over_n=[0]*609,before_n=[1024]*609,
                  before_p=[.5/1025]*609,after_p=[.12]*609,
                  date=['2023-11-01']*300+['2024-10-01']*309,
                  block=['2023_09']*300+['2024_05']*309))
        with tempfile.TemporaryDirectory() as f:
            a=c.tail_calibration(d,Path(f))
            d.loc[300:,'actual']=11
            b=c.tail_calibration(d,Path(f))
            self.assertEqual(a['offset'],b['offset'])
            self.assertNotEqual(a['observed'],b['observed'])
            d.loc[300:,'date']='2023-11-01'
            self.assertRaises(ValueError,c.tail_calibration,d,Path(f))


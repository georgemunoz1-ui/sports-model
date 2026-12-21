import json, sys, unittest
from pathlib import Path
from copy import deepcopy
base=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(base/'scripts'))
from slate_safety import flags, total_control, report_delta
from check_p0 import build

class Controls(unittest.TestCase):
    def test_no_forecast_block(self):
        for lg in ['NFL','NBA','NHL','CBB','FBS','FCS','MLS']:
            for p in [None,True,float('nan'),.49,.6,1.1]:
                x=total_control(dict(league=lg),{},p)
                self.assertFalse(x['forecast_blocked'] or x['action_authority'] or x['official_units'])
                self.assertEqual('TOTAL_PROBABILITY_UNAVAILABLE' in x['selection_flags'],p!=.6)
    def test_cbb(self):
        g=dict(league='CBB',neutral=True,orientation='CONFLICT',both_d1=False)
        m=dict(margin_mean=-21)
        frozen=deepcopy((g,m))
        f=flags(g,m,.60)
        self.assertEqual(len(f),6)
        self.assertNotIn('CBB_TOTAL_GE60_UNQUALIFIED',flags(g,m,.599999))
        self.assertEqual(frozen,(g,m))
    def test_nfl(self):
        g=dict(league='NFL')
        self.assertIn('NFL_REPORT_MISSING',flags(g,dict(report_missing_count=2),.6))
        self.assertIn('NFL_REPORT_COVERAGE_UNKNOWN',flags(g,dict(report_missing_count=False),.6))
        self.assertEqual(['NFL_REPORT_SENSITIVITY_UNQUALIFIED'],flags(g,dict(report_missing_count=0,report_verified=True,inactives_verified=True),.5))
    def test_traces(self):
        inp=json.loads((base/'p0-inputs.json').read_text())
        out=build(inp)
        self.assertEqual(out['hosted_high']['won'],0)
        self.assertEqual(out['high']['ALL']['won'],4)
        for a,b in inp['pairs']:
            d=report_delta(a,b)
            self.assertAlmostEqual(d['report_missing'],-11.1822253968)
            self.assertAlmostEqual(d['shadow_change'],d['personnel']+d['other']+d['unknown_role'])
            for key,val in [('model_artifact_sha256','x'),('cutoff_utc',b['event']['start_time_utc'])]:
                with self.assertRaises(ValueError): report_delta(a,dict(b,**{key:val}))
            b['arms']['combined']['contribution_trace']['total_points']['linear_value']+=1
            with self.assertRaises(ValueError): report_delta(a,b)
if __name__=='__main__': unittest.main()

import unittest, tempfile, json
from pathlib import Path
from scripts.council_views import render
class Council(unittest.TestCase):
 def test_epoch(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)
   card=dict(games=[dict(id='1',league='NBA',quote={})],built='2026-12-21T10:00:00Z',day='2026-12-21')
   (p/'card.json').write_text(json.dumps(card))
   m=p/'markets.csv'
   m.write_text('event,market,side,league,odds,quoted\n1,ML,H,NBA,100,True\n')
   a=render(p)
   self.assertEqual(a['panels'],8)
   self.assertEqual(a,render(p))
   m.write_text(m.read_text().replace('100','120'))
   self.assertNotEqual(a['render_id'],render(p)['render_id'])
   self.assertEqual(len(list((p/'epochs').iterdir())),2)
   m.write_text(m.read_text()+m.read_text().splitlines()[1])
   with self.assertRaises(ValueError):render(p)

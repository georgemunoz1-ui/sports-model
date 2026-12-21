import unittest, tempfile, json
from pathlib import Path
from scripts.council_views import render
class Council(unittest.TestCase):
 def test_epoch(self):
  with tempfile.TemporaryDirectory() as d:
   p=Path(d)
   card=dict(games=[dict(id='1',league='NBA',home='H',away='A',quote={})],built='2026-12-21T10:00:00Z',day='2026-12-21')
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


class Coverage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.game = dict(id='1', league='MLS', home='Home', away='Away', quote={})
        self.card = dict(games=[self.game], day='2026-12-21', built='2026-12-21T10:00:00Z')

    def show(self, rows):
        (self.root/'card.json').write_text(json.dumps(self.card))
        (self.root/'markets.csv').write_text('event,market,side,league,odds,quoted\n'+rows)
        return render(self.root)

    def test_missing_draw_and_held_fixture(self):
        self.card['games'].append(dict(self.game, id='2', league='NBA'))
        report = self.show('1,ML,Home,MLS,,False\n1,ML,Away,MLS,,False\n')
        self.assertEqual(report['missing_sides'], 11)
        self.assertEqual(report['coverage'][0]['ML']['missing'], ['Draw'])
        self.assertEqual(report['coverage'][1]['ATS']['missing'], ['Home','Away'])
        self.assertIn('No independent ballots', (self.root/'dashboard.html').read_text())

    def test_foreign_sides_rejected(self):
        for row in ('1,ML,Other,MLS', '1,ML,Home,NBA','1,ATS,Draw,MLS','1,OU,Home,MLS'):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.show(row+',100,True\n')

    def test_duplicated_fixture_rejected(self):
        self.card['games'] *= 2
        with self.assertRaises(ValueError):
            self.show('')

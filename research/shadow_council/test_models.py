from unittest import TestCase
from .models import FORM, ANALOG, TRACKS, settle, challengers
from .freeze import contract, compare


class Models(TestCase):
    def test_tracks(self):
        history={str(i):('1','2',1+i%5,i%4,False,f'2026-01-{i//2+1:02}T12:00Z') for i in range(48)}
        for league in TRACKS:
            laws=challengers(history,'1','2',False,league)
            self.assertNotEqual(laws[FORM],laws[ANALOG])
            for law in laws.values():
                self.assertAlmostEqual(sum(p for h,a,p in law),1)
                if league not in ('MLS','NFL'):
                    self.assertTrue(all(h!=a for h,a,p in law))
        with self.assertRaises(ValueError):
            challengers(history,'1','3',True,'FCS')

    def test_push_draw_orientation(self):
        law=[[3,1,.4],[2,2,.25],[1,2,.35]]
        self.assertEqual(settle(law,'ML',None,'MLS')['p'],[.4,.35,.25])
        self.assertEqual(settle(law,'ML',None,'NFL')['push'],.25)
        self.assertAlmostEqual(settle(law,'ATS',-2,'NFL')['push'],.4)
        self.assertEqual(settle(law,'OU',3.5,'NFL')['p'],[.65,.35])
        with self.assertRaises(ValueError):
            settle(law,'ATS',.25,'MLS')

    def test_reference_never_promoted(self):
        law=[[3,1,.4],[1,2,.6]]
        r=dict(league='NFL',laws={FORM:law,ANALOG:law,'reference':law},
               qb=dict(ml_home=.58))
        cells=compare(r,dict(home_ml=-110,away_ml=-110,home_line=-1.5))
        self.assertTrue(cells['ML']['matched'])
        self.assertAlmostEqual(cells['ML']['arms']['incumbent']['p'][0],.58)
        self.assertNotIn('incumbent',cells['ATS']['arms'])
        self.assertIsNone(cells['ATS']['market'])
        self.assertFalse(cells['OU']['arms'])
        self.assertIsNone(contract('MLS','ML',dict(home_ml=110,away_ml=200))['market'])
        self.assertIsNone(contract('FCS','ATS',dict(home_line=-1.25)))

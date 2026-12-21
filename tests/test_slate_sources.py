import datetime as dt
from pathlib import Path
import sys
import unittest
import tempfile
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import slate_sources as s

class Sources(unittest.TestCase):
    def sample(self,iso):
        e=dict(date=iso,id='100',status={'type':dict(name='STATUS_SCHEDULED',state='pre')},
               competitions=[dict(neutralSite=False,competitors=[dict(homeAway=x,team=dict(id=str(i),displayName=x,abbreviation=x.upper())) for i,x in enumerate(['home','away'])])])
        return s.extract(e,dict(league='CBB',file='raw',captured='2026-12-21T09:00:00Z'),dt.date(2026,12,21))

    def test_local(self):
        self.assertEqual(self.sample('2026-12-22T07:59:00Z')['aabbr'],'AWAY')
        self.assertIsNone(self.sample('2026-12-22T08:00:00Z'))
        self.assertEqual(self.sample('2026-12-21T08:00:00Z')['excluded'],'START_PASSED')

    def test_quotes(self):
        x=dict(provider=dict(name='Book'),moneyline=dict(home=dict(close=dict(odds='OFF')),away=dict(close=dict(odds='+105'))),total=dict(over=dict(close=dict(line='o5',odds='EVEN')),under=dict(close=dict(line='u6',odds='-110'))))
        self.assertEqual(s.quote([x],'capture','NHL'),dict(book='Book',captured='capture',away_ml=105))
        self.assertEqual(s.quote([x],'capture','MLS'),{})
        x['total']['under']['close']['line']='u5'
        self.assertEqual(s.quote([x],'capture','NHL')['over'],100)

    def test_same_book(self):
        from slate_supplement import parse
        labels=['Market','Away Moneyline','Home Moneyline','Away Spread','Home Spread','Over Total','Under Total']
        vals=['FD','+160','-190','+4 -112','-4 -108','152.5 -110','152.5 -110']
        src='<table class="odds">'+''.join(f'<tr><td>{label}</td><td>Best</td><td>{v}</td></tr>' for label,v in zip(labels,vals))+'</table>'
        self.assertEqual(parse(src,'now')['home_line'],-4)
        self.assertEqual(parse(src.replace('-4 -108','-5 -108'),'now'),{})
        self.assertEqual(parse(src.replace('+160','-'),'now'),{})

    def test_write_once(self):
        with tempfile.TemporaryDirectory() as d, patch.object(s,'pull',return_value=({'status':'failed'},[])) as get:
            self.assertEqual(s.capture('2026-12-21',Path(d)),[])
            self.assertEqual(get.call_count,18)
            with self.assertRaises(FileExistsError):
                s.capture('2026-12-21',Path(d))

if __name__=='__main__':
    unittest.main()

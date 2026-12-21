from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from slate_supplement import recover_quote


def table(*offers):
    labels=['Market','Away Moneyline','Home Moneyline','Away Spread','Home Spread','Over Total','Under Total']
    return '<table class="odds">'+''.join('<tr>'+''.join('<td>'+x+'</td>' for x in row)+'</tr>' for row in zip(labels,['Best']*7,*offers))+'</table>'


class Partial(unittest.TestCase):
    partial=['FD','-','-','+4 -112','-4 -108','152.5 -110','152.5 -110']

    def test_paired_recovery(self):
        src=table(self.partial)
        q=recover_quote(src,'stamp',{})
        self.assertEqual(q,dict(book='FanDuel',captured='stamp',home_line=-4,total=152.5,away_ats=-112,home_ats=-108,over=-110,under=-110))
        self.assertEqual(recover_quote(src,'later',q),{})
        self.assertEqual(recover_quote(src,'later',dict(book='old',captured='old',away_ml=110)),{})

    def test_bad_pairs(self):
        for i,val in ((1,'125'),(4,'-5 -110'),(5,'152.5 -90'),(6,'151.5 -110')):
            offer=self.partial[:]
            offer[i]=val
            self.assertEqual(recover_quote(table(offer),'stamp',{}),{})

    def test_complete_priority(self):
        q=recover_quote(table(self.partial,['DK','+110','-130']+self.partial[3:]),'stamp',{})
        self.assertEqual(q['book'],'Draft Kings')
        self.assertEqual(q['away_ml'],110)

import unittest,json,hashlib
from starter_gate import validate
class Tests(unittest.TestCase):
    def check(self,want,change=None,cut='2026-12-20T12:30:00Z',missing=False,tamper=False):
        start='2026-12-20T13:00:00Z'; t='2026-12-20T11:00:00Z'
        roles={'OTT':['G'],'CHI':['G']};raw={};pins={}
        for team in roles:
            doc=dict(event_id='test',team=team,start=start,observed=t,published=t,status='confirmed',report_complete=True,players={'G':dict(player_id=team+'1',status='confirmed')})
            if change and team=='CHI':doc.update(change)
            raw[team]=json.dumps(doc).encode()
            pins[team]=dict(sha256=hashlib.sha256(raw[team]).hexdigest(),captured='2026-12-20T12:20:00Z')
        if missing:del raw['OTT']
        if tamper:raw['CHI']+=b' '
        self.assertEqual(validate('test',start,cut,roles,pins,raw),want)
    def test_valid_boundary(self):self.check('STARTER_CHECK_ONLY_PASS')
    def test_missing(self):self.check('HOLD_TEAMS',missing=True)
    def test_stale(self):self.check('HOLD_CLOCK',dict(observed='2026-12-20T10:59:59Z'))
    def test_future(self):self.check('HOLD_CLOCK',cut='2026-12-20T12:19:59Z')
    def test_after(self):self.check('POST_START',cut='2026-12-20T13:00:00Z')
    def test_identity(self):self.check('HOLD_IDENTITY',dict(event_id='old'))
    def test_projection(self):self.check('HOLD_UNCONFIRMED',dict(status='projected'))
    def test_missing_player(self):self.check('HOLD_ROLES',dict(players={}))
    def test_duplicate_player(self):self.check('HOLD_PLAYER',dict(players={'G':dict(player_id='OTT1',status='confirmed')}))
    def test_incomplete(self):self.check('HOLD_UNCONFIRMED',dict(report_complete='True'))
    def test_naive(self):self.check('HOLD_INVALID',dict(observed='2026-12-20T11:00:00'))
    def test_tamper(self):self.check('HOLD_DIGEST',tamper=True)
if __name__=='__main__':unittest.main()

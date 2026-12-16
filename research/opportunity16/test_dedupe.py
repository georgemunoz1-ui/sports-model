import unittest
from dataclasses import replace
if __package__:
    from .dedupe import Capture, dedupe
else:
    from dedupe import Capture, dedupe

base = Capture('a', 'game', 'points', 'over', '2026-01-01T10:00:00Z',
               'book', '10.5', 'player', published=True, price='-110')


class TestDedupe(unittest.TestCase):
    def test_retry(self):
        alias = replace(base, id='b', line='10.50', price='−110',
                        at='2026-01-01T05:00:00-05:00')
        r = dedupe([alias, base, base])
        self.assertEqual((r.retries, len(r.unique), r.first[0].id), (2, 1, 'a'))

    def test_conflicts(self):
        for other in (replace(base, player='p2'), replace(base, id='b', price=-120),
                      replace(base, id='b', payload='changed')):
            r = dedupe([base, other, replace(base, id='alias')])
            self.assertEqual((len(r.conflicts), len(r.unique)), (3, 0))

    def test_chronology(self):
        rows = [replace(base, id='b', at='2026-01-01T11:00:00Z'),
                replace(base, id='c', published=False, at='2026-01-01T09:00:00Z'),
                replace(base, id='d', phase='live'), base]
        r = dedupe(rows)
        self.assertEqual(r, dedupe(reversed(rows)))
        self.assertEqual([x.id for x in r.first+r.later+r.live], ['a','b','d'])
        self.assertEqual(r.counts['underlying'], 1)

    def test_grain(self):
        r = dedupe([base, replace(base, id='b', side='under'),
                    replace(base, id='c', book='other'), replace(base, id='d', line=11),
                    replace(base, id='e', player='p2'), replace(base, id='f', market='assists'),
                    replace(base, id='g', event='another')])
        self.assertEqual(r.counts, dict(rows=7, unique=7, retries=0, conflicts=0,
            fixtures=2, underlying=4, lines=5, first=7, later=0, live=0))

    def test_fixture(self):
        r = dedupe([replace(base, id=s+m, player=None, market=m, side=s,
                            line=None, price='', published=False)
                    for m in ('winner','margin','total') for s in ('1','2')])
        self.assertEqual((r.counts['fixtures'], r.counts['underlying'], len(r.first)), (1,3,0))

    def test_invalid(self):
        for kw in (dict(at='2026-01-01'), dict(player=''), dict(phase='?'), dict(line='NaN')):
            with self.assertRaises(ValueError):
                dedupe([replace(base, **kw)])

class FirstPublication(unittest.TestCase):
    def test_ambiguous_first(self):
        conflicting = replace(base, id='b', payload='conflict')
        later = replace(base, id='c', at='2026-01-01T10:01:00Z')
        d = dedupe([base, conflicting, later])
        self.assertEqual((len(d.first),len(d.later),len(d.conflicts)), (0,1,2))

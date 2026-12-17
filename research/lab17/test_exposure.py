"""Hosted regression checks for the research-only cap."""
import unittest

if __package__:
    from .exposure import cap
else:
    from exposure import cap


def item(pid, score, market='PTS', scripts=('common',), event='game'):
    return dict(league='NBA', event=event, player_id=pid, market=market,
                z_score=score, scripts=scripts)


class TestCaps(unittest.TestCase):
    def test_best_per_player_survives_input_order(self):
        a = item('p', 0.8)
        b = item('p', 1., 'PRA')
        c = item('q', .92)
        for group in [[a,b,c],[c,b,a]]:
            self.assertEqual(cap(group, one_per_game=False, script_cap=2),[b,c])

    def test_cap_every_script(self):
        a = item('p', 1., scripts=['minutes','pace'])
        b = item('q', .85, scripts=['pace'])
        c = item('r', .75, scripts=['defense'])
        self.assertEqual(cap([a,b,c],one_per_game=False),[a,c])
        self.assertEqual(cap([a,b,c]),[a])

    def test_no_cross_game_collision_on_scripts(self):
        a = item('p',1.)
        b = item('q',.85,event='other')
        self.assertEqual(cap([a,b]),[a,b])

    def test_unknown_script_is_conservative(self):
        a = item('p',1.,scripts=[])
        b = item('q',.85,scripts=['usage'])
        self.assertEqual(cap([a,b],one_per_game=False),[a])

    def test_rejects_duplicate_and_bad_score(self):
        a = item('p',1.)
        with self.assertRaises(ValueError):
            cap([a,a])
        with self.assertRaises(ValueError):
            cap([item('p',float('nan'))])


if __name__=='__main__':
    unittest.main()

import json
import unittest
if __package__:
    from .arena import packet
else:
    from arena import packet


class PacketTest(unittest.TestCase):
    def test_aliases_no_named_deltas(self):
        keys = ('brier','log_loss','hits','calls','bias','sharpness')
        metrics = {name:dict(dict.fromkeys(keys,i),delta_vs_alpha=0)
                   for i,name in enumerate(['alpha','beta','gamma'])}
        report = {'ml':dict(metrics=metrics,decisions=12,equalities=1)}
        public, key = packet(report,19)
        self.assertEqual((public,key),packet(report,19))
        for name in metrics:
            self.assertNotIn(name,json.dumps(public))
        self.assertEqual(set(key['ml'].values()),set(metrics))
        for code,name in key['ml'].items():
            self.assertEqual(public['ml']['measurements'][code]['hits'],metrics[name]['hits'])

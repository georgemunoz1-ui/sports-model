import sys
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import numpy as np
from scripts import research_designation_totals as total
from scripts import fixture_recovery as fixture
from pipelines.cards.adapters import nfl
from models.nfl.contextual.recovered_inference import digest

class ResearchTests(unittest.TestCase):
    def test_isolated_total(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            tasks={}
            for idx in ['bad','late','ok']:
                (root/idx).mkdir()
                tasks[idx]=dict(event=dict(event_id=idx,start_time_utc=('2001' if idx=='late' else '2100')+'-01-01T00:00:00Z'),
                    base={},context={},cutoff='2025-01-01T00:00:00Z',model_id='combined')
            fixture.save(root/'inputs.json',dict(model_digest=digest({}),tasks=tasks))
            trace=dict(selected_arm='combined',action_authority=False,market_input=False)
            with patch.dict(sys.modules,fixture_recovery=fixture), patch.object(nfl,'load_artifact',return_value={}), patch.object(nfl,'run',side_effect=[ValueError('TEST'),(trace,None,np.full((100000,2),22))]) as mocked:
                total.worker(root)
            self.assertEqual(mocked.call_count,2)
            for name in ('bad','late'):
                self.assertTrue((root/name/'refusal.json').exists())
                self.assertFalse((root/name/'result.json').exists())
            reply=json.loads((root/'ok/result.json').read_bytes())
            self.assertEqual(reply['mean_total'],44)
            self.assertFalse(reply['action_authority'] or reply['settlement_eligible'] or reply['registration_eligible'])

    def test_parent_pins_selected_seed(self):
        from scripts.daily_nfl_recovery import SEED_ID, WEEK12_SEED_ID
        for selected, received, ok in [(WEEK12_SEED_ID,WEEK12_SEED_ID,True),
                                       (SEED_ID,SEED_ID,True),(SEED_ID,WEEK12_SEED_ID,False),
                                       ('unknown','unknown',False)]:
            with tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                payload=dict(events=[dict(event_id='g',gameday='2026-12-20',
                    start_time_utc='2099-12-20T19:00:00Z')],model_digest='model',
                    event_inputs={'g':{'context':{'weekly_state':{'state_id':'state'}}}})
                fixture.save(root/'event_package.json',payload)
                fixture.save(root/'card.json',{})
                fixture.save(root/'fresh_run_receipt.json',dict(seed_id=received,state_id='state',
                    package_sha256=fixture.digest((root/'event_package.json').read_bytes()),
                    card_sha256=fixture.digest((root/'card.json').read_bytes()),forecast_consumption_verified=True))
                result=dict(card='card.json',verified_event_ids=['g'],state_id='state',seed_id=selected)
                with patch('scripts.daily_nfl_recovery.verify_checkout',return_value=root), \
                     patch('scripts.nfl_contract_products.status_directory',return_value=root), \
                     patch.object(total,'prepare',return_value={}),patch.object(total.subprocess,'run') as run:
                    if ok:
                        total.run_stage('2026-12-20',root,root,root,result)
                        self.assertEqual(run.call_args.kwargs['env']['NFL_WEEKLY_STATE_SEED_SHA256'],selected)
                    else:
                        with self.assertRaisesRegex(ValueError,'UNBOUND_PARENT'):
                            total.run_stage('2026-12-20',root,root,root,result)
                        run.assert_not_called()

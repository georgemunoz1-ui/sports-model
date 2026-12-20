"""Synthetic structural controls; no historical outcomes, models or source access."""
from copy import deepcopy
import unittest
from research import v3_overfitting as v

H="a"*64; J="b"*64
def event(e,d,clock_basis="AUTHENTICATED"):
    return {"event_id":"NBA:"+str(e),"league":"NBA","slate":d,"start_utc":d+"T20:00:00Z",
            "forecast_cutoff_utc":d+"T19:00:00Z","result_available_utc":d+"T23:00:00Z",
            "clock_basis":clock_basis,"forecast_sha256":H,"result_source_sha256":J}
def folds():
    a,b,c,d=[event(i,"2026-11-0"+str(i)) for i in range(1,5)]
    return [{"fold_id":"outer1","train":[a,b],"calibration":[c],"evaluation":[d],
             "inner_folds":[{"fold_id":"inner1","train":[a],"validation":[b]}],
             "selected_candidate_sha256":H}]
def protocol():
    return {"study_id":"new-test","league":"NBA","product":"winner_binary","settlement":"FULL_GAME_OT",
            "confirmation_start":"2026-12-13","confirmation_end":"2027-01-31","frozen_at_utc":"2026-12-12T20:00:00Z",
            "inspected_slates":["2026-12-12"],"lead_seconds":3600,"selection_rule_sha256":H,"source_policy_sha256":H,
            "cohort_policy_sha256":H,"metric_family_sha256":H,"multiplicity":"HOLM_FWER_0.05","bootstrap_replicates":2000,
            "confirmation_fixed":True,"optional_stopping":False,"retune_confirmation":False,
            "models":[{"model_id":"external-v1","role":"EXTERNAL",**{k:H for k in v.IDENTITY_FIELDS}}]}
def snapshot(p):
    return {"event_id":"NBA:9","model_id":"external-v1","product":"winner_binary","role":"EXTERNAL","league":"NBA",
            "settlement":"FULL_GAME_OT","slate":"2026-12-13","start_utc":"2026-12-13T20:00:00Z",
            "forecast_cutoff_utc":"2026-12-13T19:00:00Z","writer_utc":"2026-12-13T19:01:00Z",
            "artifact_created_utc":"2026-12-13T19:02:00Z","registered_at_utc":"2026-12-13T19:03:00Z",
            "clock_basis":"AUTHENTICATED","protocol_sha256":v.digest(p),
            **{k:H for k in (*v.IDENTITY_FIELDS,"forecast_sha256","artifact_sha256","registration_receipt_sha256","input_snapshot_sha256")},
            "sources":[{"role":"EXTERNAL","sha256":H,"captured_at_utc":"2026-12-13T18:55:00Z",
                        "provider_observed_at_utc":"2026-12-13T18:50:00Z","clock_basis":"PROVIDER_OBSERVED"}]}
def membership(r):
    return [{k:r[k] for k in ("event_id","model_id","product")}]
def paired():
    m={"common_cohort_sha256":H,"brier_delta":-.004,"ci_upper":-.001,"logloss_delta":-.002,"calibration_non_degraded":True}
    return {"nested_oot_verified":True,"frozen_confirmation_verified":True,"external_pregame_clock_verified":True,
            "subgroup_noninferiority_verified":True,"multiplicity_verified":True,"unique_events":500,"unique_slates":45,
            "effective_events":300,"effective_n_method_sha256":J,"common_cohort_sha256":H,"versus_native":dict(m),"versus_external":dict(m)}

class OverfitTests(unittest.TestCase):
    def wf(self,f=None,**kwargs):
        return v.walk_forward_guard(f if f is not None else folds(),league="NBA",candidate_hashes=[H,J],confirmation_start="2026-12-13",**kwargs)
    def test_valid_nested_fold(self):
        r=self.wf();self.assertEqual(r["unique_evaluation_events"],1);self.assertFalse(r["authentication_performed"])
    def test_late_result(self):
        f=folds();f[0]["train"][-1]["result_available_utc"]="2026-11-03T19:00:00Z"
        with self.assertRaisesRegex(ValueError,"LABEL_AFTER_NEXT_CUTOFF"):self.wf(f)
    def test_same_slate_cross_partition(self):
        f=folds();f[0]["calibration"]=[event(7,"2026-11-02")]
        with self.assertRaisesRegex(ValueError,"PARTITION_SLATE_ORDER"):self.wf(f)
    def test_inner_must_be_outer_train(self):
        f=folds();f[0]["inner_folds"][0]["validation"]=deepcopy(f[0]["calibration"])
        with self.assertRaisesRegex(ValueError,"INNER_OUTSIDE_OUTER_TRAIN"):self.wf(f)
    def test_inner_required_and_grid_frozen(self):
        f=folds();f[0]["inner_folds"]=[]
        with self.assertRaisesRegex(ValueError,"NESTED_TUNING_REQUIRED"):self.wf(f)
        f=folds();f[0]["selected_candidate_sha256"]="c"*64
        with self.assertRaisesRegex(ValueError,"UNDECLARED_CANDIDATE"):self.wf(f)
    def test_outer_reuse_and_inspected_confirmation(self):
        f=folds();g=deepcopy(f[0]);g["fold_id"]="outer2"
        with self.assertRaisesRegex(ValueError,"OUTER_EVALUATION_REUSE"):self.wf(f+[g])
        f=folds();f[0]["evaluation"]=[event(8,"2026-12-13")]
        with self.assertRaisesRegex(ValueError,"CONFIRMATION_CONTAMINATION"):self.wf(f)
    def test_reconstruction_only_development(self):
        f=folds();f[0]["evaluation"][0]["clock_basis"]="RECONSTRUCTED_ASSUMPTION"
        with self.assertRaisesRegex(ValueError,"CLOCK_BASIS"):self.wf(f)
        self.assertTrue(self.wf(f,allow_reconstructed=True)["reconstructed_rows_present"])
    def test_protocol_late_freeze_or_inspected_slate(self):
        p=protocol();p["frozen_at_utc"]="2026-12-13T08:00:00Z"
        with self.assertRaisesRegex(ValueError,"LATE_PROTOCOL_FREEZE"):v.protocol_guard(p)
        p=protocol();p["confirmation_start"]="2026-12-12";p["frozen_at_utc"]="2026-12-11T20:00:00Z"
        with self.assertRaisesRegex(ValueError,"INSPECTED_CONFIRMATION_WINDOW"):v.protocol_guard(p)
        p=protocol();p["optional_stopping"]=True
        with self.assertRaisesRegex(ValueError,"WINDOW_POLICY"):v.protocol_guard(p)
    def test_snapshot_valid_structure_only(self):
        p=protocol();r=snapshot(p);out=v.snapshot_guard(p,[r],expected_membership=membership(r))
        self.assertEqual(out["status"],"PASS_STRUCTURE_NOT_AUTHENTICATION");self.assertFalse(out["canonical_registration_created"])
    def test_snapshot_missing_duplicate_or_changed_cutoff(self):
        p=protocol();r=snapshot(p);mem=membership(r)
        with self.assertRaisesRegex(ValueError,"MISSING_ENROLLED_ROWS"):v.snapshot_guard(p,[],expected_membership=mem)
        with self.assertRaisesRegex(ValueError,"UNEXPECTED_OR_DUPLICATE"):v.snapshot_guard(p,[r,r],expected_membership=mem)
        q=deepcopy(r);q["forecast_cutoff_utc"]="2026-12-13T19:00:01Z"
        with self.assertRaisesRegex(ValueError,"SNAPSHOT_CLOCK"):v.snapshot_guard(p,[q],expected_membership=mem)
    def test_late_registration_or_model_drift(self):
        p=protocol();r=snapshot(p);q=deepcopy(r);q["registered_at_utc"]=q["start_utc"]
        with self.assertRaisesRegex(ValueError,"SNAPSHOT_CLOCK"):v.snapshot_guard(p,[q],expected_membership=membership(r))
        q=deepcopy(r);q["fit_sha256"]=J
        with self.assertRaisesRegex(ValueError,"FROZEN_MODEL_DRIFT"):v.snapshot_guard(p,[q],expected_membership=membership(r))
    def test_external_missing_clock_future_and_cohort_mix(self):
        p=protocol();r=snapshot(p)
        for k,val,msg in (("clock_basis","RETRIEVAL_ONLY","EXTERNAL_OBSERVATION_REQUIRED"),("captured_at_utc","2026-12-13T19:10:00Z","SOURCE_AFTER_CUTOFF")):
            q=deepcopy(r);q["sources"][0][k]=val
            with self.assertRaisesRegex(ValueError,msg):v.snapshot_guard(p,[q],expected_membership=membership(r))
        q=deepcopy(r);q["role"]="NATIVE"
        with self.assertRaisesRegex(ValueError,"FROZEN_MODEL_DRIFT"):v.snapshot_guard(p,[q],expected_membership=membership(r))
    def test_outcome_and_reconstructed_confirmation_refused(self):
        p=protocol();r=snapshot(p);q=deepcopy(r);q["observed_outcome"]=1
        with self.assertRaisesRegex(ValueError,"OUTCOME_IN_ENROLLMENT"):v.snapshot_guard(p,[q],expected_membership=membership(r))
        q=deepcopy(r);q["clock_basis"]="RECONSTRUCTED_ASSUMPTION"
        with self.assertRaisesRegex(ValueError,"RECONSTRUCTED_CONFIRMATION_REFUSED"):v.snapshot_guard(p,[q],expected_membership=membership(r))
    def test_ensemble_requires_both_controls(self):
        def gate(a,weights=[.5,.5],verified=True):
            return v.ensemble_activation_guard(weights=weights,product="winner_binary",paired=a,protocol={"min_effective_events":250,"power_plan_sha256":H},evidence_verified=verified)
        self.assertEqual(gate(paired()),"PASS_ENSEMBLE_RESEARCH_GATE_ONLY")
        self.assertEqual(gate(paired(),[1.,0.]),"NATIVE_ONLY_NO_EXTERNAL_ACTIVATION")
        self.assertEqual(gate(paired(),[.8,.8]),"BLOCKED_INVALID_WEIGHTS")
        self.assertEqual(gate(paired(),verified=False),"BLOCKED_UNVERIFIED_EVIDENCE")
        a=paired();a["versus_external"]["brier_delta"]=.001
        self.assertEqual(gate(a),"HOLD_NO_DUAL_BENCHMARK_IMPROVEMENT")
        a=paired();a["versus_external"]["common_cohort_sha256"]=J
        self.assertEqual(gate(a),"BLOCKED_COHORT")
        for k,val in (("unique_events",399),("unique_slates",39),("effective_events",249)):
            a=paired();a[k]=val;self.assertEqual(gate(a),"INSUFFICIENT_SAMPLE")
        a=paired();a["subgroup_noninferiority_verified"]=False
        self.assertEqual(gate(a),"BLOCKED_VALIDATION_CONTRACT")
    def test_plan_code_sync(self):
        import json
        from pathlib import Path
        p=json.loads((Path(__file__).resolve().parents[2]/"docs/research/V3_EXECUTION_PLAN_20261211.json").read_text())
        d=p["overfitting_mitigation"]
        self.assertEqual(set(d["diagnostic_slates_excluded_from_confirmation"]),v.DIAGNOSTIC_SLATES)
        self.assertEqual(set(d["cohort_roles"]),v.ROLES)
        self.assertEqual(d["ensemble"]["activation_min_unique_events"],v.MIN_ENSEMBLE_EVENTS)
        self.assertEqual(d["ensemble"]["activation_min_slates"],v.MIN_ENSEMBLE_SLATES)
        self.assertEqual(d["inference"]["min_bootstrap_replicates"],v.MIN_BOOTSTRAP)
        self.assertEqual(d["disposition"]["official_units"],0)
        self.assertFalse(d["disposition"]["action_authority"])
if __name__=="__main__":unittest.main()

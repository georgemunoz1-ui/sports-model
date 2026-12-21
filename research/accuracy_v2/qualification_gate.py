"""Run explicit offline controls before paired capture or forward readback."""
import unittest

CONTROLS = (
    "test_forward_qualification.ForwardTests.test_select_only_at_both_boundaries",
    "test_forward_qualification.ForwardTests.test_join_binding_and_duplicates",
    "test_forward_qualification.ForwardTests.test_quarantine_blocks_sibling_markets_and_revisions",
    "test_forward_qualification.ForwardTests.test_all_gates_strict",
    "test_candidate.Candidates.test_rule_and_authority",
    "test_candidate.Candidates.test_pairing_and_immutable_rule",
    "test_candidate.Candidates.test_candidate_quarantine_floors",
    "test_candidate.Candidates.test_candidate_mature_bucket_positive",
)

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromNames(
        [f"{__package__}.{case}" for case in CONTROLS])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if (not result.wasSuccessful() or result.skipped or result.expectedFailures
            or result.testsRun != len(CONTROLS)):
        raise SystemExit("FORWARD_QUALIFICATION_BLOCKED")

"""Offline sensitivity analysis for three frozen #113 NFL moneylines."""
import hashlib
import json
import math
import sys
from pathlib import Path

CARD_SHA256 = "2da3293d0557db5f558427b6780b451df6d4b5669e9cbead506b7b7de7dfd5b1"
# Recorded Gate extract fields (side, model sample, fair probability).
GATE = {
    "2026_15_CLE_NYG": ("away", .60187, .4447196577347443),
    "2026_15_DET_MIN": ("away", .59255, .381213370957239),
    "2026_15_DAL_LA": ("home", .53385, .653381468643758),
}


def away(logit):
    return 100 / (1 + math.exp(logit))


def compare(analytic, simulated, gate, fair):
    """Use away percentages throughout. Never let a draw replace a fitted estimate."""
    values = (analytic, simulated, gate, fair)
    if not all(0 <= x <= 100 for x in values):
        raise ValueError("Invalid probability")
    gaps = [x - fair for x in values[:3]]
    labels = [abs(g) >= 12 - 1e-13 for g in gaps]
    return dict(gap_pp=gaps[0], simulation_gap_pp=gaps[1], gate_sample_gap_pp=gaps[2],
                threshold_conflict=len(set(labels)) > 1, status="HOLD", action_authority=False)


def replay(raw):
    if hashlib.sha256(raw).hexdigest() != CARD_SHA256:
        raise ValueError("Expected the reviewed #113 bytes")
    rows = json.loads(raw)["forecasts"]
    results = {}
    for event, (side, sample, fair) in GATE.items():
        row, = [r for r in rows if r["event_id"] == event]
        if (event.split("_")[2:] != [row["away_team"], row["home_team"]]
                or row["model_winner"] != row[side + "_team"]):
            raise ValueError("Team or side mismatch")
        heads = row["diagnostics"]["arms"]
        for arm in ("base", "qb"):
            trace = heads[arm]["contribution_trace"]["home_win"]
            terms = trace["features"]
            z = trace["intercept"] + math.fsum(terms.values())
            if abs(z - trace["linear_value"]) > 1e-12 or abs(
                    away(z) / 100 - (1 - row[arm + "_home_probability"])) > 1e-12:
                raise ValueError("Broken logit identity")
        market = 100 * (fair if side == "away" else 1 - fair)
        base = 100 * (1 - row["base_home_probability"])
        centered = away(z - math.fsum(v for k, v in terms.items() if k.startswith("qb_")))
        binary = row["simulation"]["binary"]
        simulated = 100 * (1 - binary["home_win_probability"])
        gate = 100 * (sample if side == "away" else 1 - sample)
        results[event] = {
            **compare(away(z), simulated, gate, market),
            "binary_draw_sha256": binary["sha256"], "binary_seed": binary["seed"],
            "binary_count": binary["count"], "gate_draw_binding": "UNVERIFIED",
            "base": base, "qb_centered": centered, "qb": away(z),
            "refit_pp": centered - base, "qb_terms_pp": away(z) - centered,
            "market": market,
            "weather_flag_centered": away(z - terms["weather_missing"]),
            "rest_centered": away(z - terms["rest_days_diff"]),
            "pd_success_centered": away(z - terms["point_differential_diff"]
                                        - terms["success_matchup_edge"]),
        }
    return results


if __name__ == "__main__":
    print(json.dumps(replay(Path(sys.argv[1]).read_bytes()), indent=2))

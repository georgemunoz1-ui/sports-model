"""Issue 173 R1. Prespecified descriptive slices of the untimed NFL replay.

All selected-side labels depend on forecasts or archived reference probabilities,
never the result. No claim of contemporaneous price disagreement or qualification.
"""
from collections import defaultdict
import json
import os
from statistics import fmean

from . import validation as v
from .scoring import binary_scores, paired_bss_ci

KEYS = (3, 6, 7, 10, 14, 17, 21)


def tags(row, mean):
    p, q, line = row["model_prob"], row["market_prob"], row["threshold"]
    conf = max(p, 1-p)
    band = "50_60" if conf < .6 else "60_70" if conf < .7 else "70_plus"
    favored = (p-.5)*(q-.5)
    role = "even" if not favored else "fav" if favored > 0 else "dog"
    conflict = (p-.5)*(mean-line) < 0
    keys = ["all", "confidence_"+band, "model_side_archive_"+role,
            "gap_12pp_plus" if abs(p-q) >= .12-1e-12 else "gap_under_12pp",
            "direction_conflict" if conflict else "no_strict_conflict"]
    if row["market"] == "ATS":
        keys.append("near_key" if min(abs(abs(line)-k) for k in KEYS) <= .5 else "off_key")
    return keys


def summarize(rows):
    ids = [r["game_id"] for r in rows]
    if len(set(ids)) != len(rows) or len({r["market"] for r in rows}) != 1:
        raise ValueError("UNPAIRED_SUBSET")
    blocks = [tuple(i.split("_")[:2]) for i in ids]
    p,q,y = ([r[k] for r in rows] for k in ("model_prob","market_prob","outcome"))
    a,b = binary_scores(p,y), binary_scores(q,y)
    skill = paired_bss_ci(p,q,y,blocks,n_boot=999)
    err = [r["error"] for r in rows]
    return dict(n=len(rows), weeks=len(set(blocks)), brier=a["brier"], archive_brier=b["brier"],
                log_loss=a["log_loss"], archive_log_loss=b["log_loss"], skill=skill["bss"],
                weekly_ci95=[skill["ci_lo"],skill["ci_hi"]] if len(set(blocks))>1 else None,
                signed_error=fmean(err), mae=fmean(map(abs,err)),
                **{k:fmean(r[k] for r in rows) for k in ("crps","expected_tail","observed_tail","coverage80")})


def report():
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Hosted replay only")
    paired = []
    audit = v.report(paired=paired)
    data = v.empirical.nfl_rows()
    laws = {}
    for year in (2023,2024,2025):
        test, pool, tie, _ = v._fold(data,year)
        for r in test:
            pred = {k:r[k] for k in ("pred_margin","pred_total","p_home")}
            m,t,w = v._score_law(pred,pool,tie)
            for total, x, y in ((False,m,r["home_margin"]),(True,t,r["total_points"])):
                scores = v._distribution(x,w,y)
                outside = (x<scores["lower80"]) | (x>scores["upper80"])
                mu = float(w@x)
                laws[r["game_id"],total] = dict(mu=mu, error=mu-y,crps=scores["crps"],
                    coverage80=scores["coverage80"],observed_tail=1-scores["coverage80"],
                    expected_tail=float(w[outside].sum()))
    sets = defaultdict(list)
    for r in paired:
        market = r["market"]
        law = laws[r["game_id"],market=="TOTAL"]
        for tag in tags(r,law["mu"]):
            sets[market,tag].append(dict(r,**law))
    return dict(source_sha256=audit["source_sha256"], n_fixtures=len(laws)//2,
                excluded_push_or_tie={m:len(laws)//2-len(sets[m,"all"]) for m in ("ML","ATS","TOTAL")},
                scope="NFL_REGULAR_FULL_GAME_OT_2023_2025_UNTIMED_DISCOVERY",
                explanation="ML/ATS location and tails use home margin; totals use total points. Signed error is mean minus final. CI is paired skill resampled by season-week.",
                unavailable=["authenticated equal-vintage gaps","personnel defect flags","prospective evidence"],
                prospective=False, action_authority=False, publication_eligible=False, official_units=0,
                cells={m+"/"+tag:summarize(rows) for (m,tag),rows in sets.items()})


if __name__ == "__main__":
    print(json.dumps(report(),allow_nan=False,sort_keys=True))

"""Audit original, settled CBB rows. No live inputs, prediction, ranking, or execution path.

Run python3 -B cbb_guard.py MATCHED.csv [--sha256 HASH] to print the JSON report.
All thresholds describe strata or the original flags. No rule changes an estimate.
"""
import argparse
import csv
import hashlib
import io
import json
import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from statistics import fmean
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo("America/Los_Angeles")
NUMERIC = """tip feature_cutoff latest_box_tip margin A_m R_m actual_margin home_score away_score
spread market orient fav_model fav_actual diff err p_fav_cover confidence""".split()
MASKS = "dog correct high batch flag matched".split()
FIELDS = set(NUMERIC + MASKS + ["id", "day", "date"])
# Retain the parent divisions. Nested 20-25 and 25+ are reported separately.
BANDS = (("[0,5)", 0, 5), ("[5,10)", 5, 10), ("[10,15)", 10, 15),
         ("[15,20)", 15, 20), ("[20,infinity)", 20, math.inf))


def read_rows(data):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    keys = reader.fieldnames or []
    if len(set(keys)) != len(keys) or not FIELDS <= set(keys):
        raise ValueError("Missing or duplicate column")
    rows, seen = [], set()
    for raw in reader:
        if None in raw or any(not raw[k] for k in FIELDS):
            raise ValueError(f"Malformed input at line {reader.line_num}")
        game = raw["id"]
        if game in seen:
            raise ValueError(f"Duplicate event {game}")
        seen.add(game)
        d = {k: float(raw[k]) for k in NUMERIC}
        if not all(math.isfinite(v) for v in d.values()):
            raise ValueError(f"Nonfinite value at {game}")
        for k in MASKS:
            if raw[k] not in ("True", "False"):
                raise ValueError(f"Missing boolean {k} at {game}")
            d[k] = raw[k] == "True"
        d.update(id=game, day=raw["day"])
        stamp = datetime.fromisoformat(raw["date"].replace("Z", "+00:00"))
        if (stamp.tzinfo is None or stamp.timestamp() != d["tip"]
                or str(stamp.astimezone(PACIFIC).date()) != d["day"]
                or not d["latest_box_tip"] < d["feature_cutoff"] <= d["tip"]):
            raise ValueError(f"Check Pacific day and feature timing at {game}")
        if (d["market"] % 1 != .5 or d["market"] <= 0 or
                any(d[k] < 0 or not d[k].is_integer() for k in ("home_score","away_score"))):
            raise ValueError(f"Requires half-points and settled integer scores at {game}")
        p = d["p_fav_cover"]
        if not 0 < p < 1:
            raise ValueError(f"Cannot grade finite unclipped log loss at {game}")
        ref = dict(market=abs(d["spread"]), orient=1 if d["spread"] < 0 else -1,
                   actual_margin=d["home_score"]-d["away_score"], A_m=d["margin"],
                   fav_model=d["orient"]*d["margin"], fav_actual=d["orient"]*d["actual_margin"],
                   diff=d["fav_model"]-d["market"], err=d["fav_actual"]-d["fav_model"],
                   confidence=max(p,1-p))
        for k, v in ref.items():
            if abs(v-d[k]) > 1e-8:
                raise ValueError(f"Inconsistent {k} at {game}")
        cover = d["fav_actual"] > d["market"]
        if (d["dog"] != (p < .5) or (p != .5 and d["correct"] != ((p > .5) == cover))
                or d["flag"] != (d["high"] or d["batch"])):
            raise ValueError(f"Inconsistent archive flag or outcome at {game}")
        d.update(cover=cover, brier=(p-cover)**2, log_loss=-math.log(p if cover else 1-p),
                 abs_error=abs(d["err"]), R_abs_error=abs(d["R_m"]-d["actual_margin"]),
                 line_abs_error=abs(d["market"]-d["fav_actual"]))
        rows.append(d)
    if not rows:
        raise ValueError("Empty archive")
    return rows


def metrics(rows):
    n = len(rows)
    direction = [d for d in rows if d["p_fav_cover"] != .5]
    info = dict(n=n, days=len({d["day"] for d in rows}), directional_n=len(direction))
    if not n:
        return info
    def avg(k):
        return fmean(d[k] for d in rows)
    hit = avg("correct")
    info.update(
        market=avg("market"), model_favorite_margin=avg("fav_model"),
        actual_favorite_margin=avg("fav_actual"), model_minus_line=avg("diff"),
        actual_minus_model=avg("err"), margin_MAE=avg("abs_error"),
        margin_RMSE=math.sqrt(fmean(d["err"]**2 for d in rows)),
        line_MAE=avg("line_abs_error"), archived_R_m_MAE=avg("R_abs_error"),
        dog_n=sum(d["dog"] for d in rows), favorite_cover_rate=avg("cover"),
        p_fav_cover=avg("p_fav_cover"), archive_correct=sum(d["correct"] for d in rows),
        archive_accuracy=hit, confidence=avg("confidence"), confidence_minus_accuracy_pp=100*(avg("confidence")-hit),
        directional_accuracy=fmean(d["correct"] for d in direction) if direction else None,
        brier=avg("brier"), log_loss=avg("log_loss"))
    return info


def difference(a,b):
    keys = ("archive_accuracy","confidence","confidence_minus_accuracy_pp","brier","log_loss",
            "margin_MAE","margin_RMSE","actual_minus_model","market")
    return {k:a[k]-b[k] for k in keys} if a["n"] and b["n"] else None


def challenge(rows):
    """Compare archived masks as provided, both with and without their intersection."""
    groups = {}
    for k in ("flag","matched"):
        out = [r for r in rows if r[k]]
        kept = [r for r in rows if not r[k]]
        if not out or not kept:
            raise ValueError("Both comparison masks must have retained and deferred rows")
        groups[k] = dict(deferred=metrics(out), retained=metrics(kept),
                         retained_share=len(kept)/len(rows),
                         deferred_incorrect=sum(not d["correct"] for d in out),
                         deferred_correct=sum(d["correct"] for d in out),
                         retained_minus_full=difference(metrics(kept),metrics(rows)))
    by_day = defaultdict(list)
    for r in rows:
        by_day[r["day"]].append(r)
    day_deltas = []
    for day, sample in by_day.items():
        a,b = [[r for r in sample if r[k]] for k in ("flag","matched")]
        if len(a)!=len(b):
            raise ValueError(f"Different daily removal counts at {day}")
        if a:
            day_deltas.append(difference(metrics(a),metrics(b)))
    left, right = [[r for r in rows if r[k] and not r[j]] for k,j in (("flag","matched"),("matched","flag"))]
    common = [r for r in rows if r["flag"] and r["matched"]]
    return dict(groups=groups, same_daily_count=True, paired_days=len(day_deltas),
                intersection=metrics(common), flag_only=metrics(left), matched_only=metrics(right),
                deferred_flag_minus_matched=difference(groups["flag"]["deferred"],groups["matched"]["deferred"]),
                retained_flag_minus_matched=difference(groups["flag"]["retained"],groups["matched"]["retained"]),
                exclusive_flag_minus_matched=difference(metrics(left),metrics(right)),
                day_equal_deferred_flag_minus_matched={k:fmean(d[k] for d in day_deltas) for k in day_deltas[0]},
                extra_correct_deferred=groups["flag"]["deferred_correct"]-groups["matched"]["deferred_correct"])


def band_metrics(rows):
    return {"all":metrics(rows), "dog":metrics([d for d in rows if d["dog"]]),
            "favorite":metrics([d for d in rows if d["p_fav_cover"]>.5]),
            "p_half":metrics([d for d in rows if d["p_fav_cover"]==.5])}


def report(data, expected=None):
    digest = hashlib.sha256(data).hexdigest()
    if expected is not None and expected != digest:
        raise ValueError("Archive digest mismatch")
    rows = read_rows(data)
    costs = challenge(rows)
    bands = {label:band_metrics([d for d in rows if lo <= d["market"] < hi]) for label,lo,hi in BANDS}
    if sum(v["all"]["n"] for v in bands.values()) != len(rows):
        raise ValueError("Spread bands do not partition the sample")
    conf = {label:band_metrics([d for d in rows if lo <= d["confidence"] < hi])
            for label,lo,hi in (("[.5,.55)",.5,.55),("[.55,.6)",.55,.6),("[.6,.65)",.6,.65),
                                ("[.65,.7)",.65,.7),("[.7,.8)",.7,.8),("[.8,1)",.8,1))}
    large = bands["[20,infinity)"]["all"]
    # Retrospective descriptions only. No externally callable policy or event-level decisions.
    notes = []
    if large["n"] and large["model_minus_line"] < 0 and large["actual_minus_model"] > 0:
        notes.append("The 20+ sample has smaller modeled favorite margins than both the line and actual margins.")
    if large["n"] and large["confidence_minus_accuracy_pp"] > 0:
        notes.append("Mean confidence exceeds observed accuracy in the 20+ sample.")
    if costs["extra_correct_deferred"] > 0:
        notes.append("The flag discards more correct rows than the comparison mask at equal daily counts.")
    if costs["intersection"]["n"]:
        notes.append("The two masks overlap. Read the exclusive comparison alongside the original masks.")
    return dict(status="RETROSPECTIVE_ONLY", authority=False, source_sha256=digest,
                first_day=min(d["day"] for d in rows), last_day=max(d["day"] for d in rows),
                diagnostics=notes, overall=band_metrics(rows), spread_bands=bands,
                nested_20_plus={label:band_metrics([d for d in rows if lo<=d["market"]<hi])
                                for label,lo,hi in (("[20,25)",20,25),("[25,infinity)",25,math.inf))},
                confidence_bands=conf, archived_masks={k:metrics([r for r in rows if r[k]]) for k in MASKS[2:4]},
                p_half_ids=[r["id"] for r in rows if r["p_fav_cover"]==.5], matched_challenge=costs,
                definitions=[
                   "Bands use the absolute archived spread. Positive actual minus model means the favorite margin was understated.",
                   "Accuracy reproduces stored correct including probability ties. Directional accuracy excludes p=0.5. Dog means p_fav_cover below 0.5.",
                   "Confidence gap is confidence minus archive accuracy in percentage points. Brier and natural log loss use the unaltered p_fav_cover against the favorite cover indicator.",
                   "R_m is a second archived margin column. Its training and provenance are unverified. All error comparisons use the same games.",
                   "The original masks match on daily count only as verified here. Differences are flag minus matched. Day-equal deltas average within-day differences.",
                   "The archive cannot establish independent pregame availability, causal effects, future performance or untouched validation. No prices or returns enter."])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",type=Path)
    parser.add_argument("--sha256")
    args=parser.parse_args()
    print(json.dumps(report(args.archive.read_bytes(),args.sha256),indent=2,allow_nan=False))

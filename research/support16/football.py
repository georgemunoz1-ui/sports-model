"""Football support audit v1. Read-only summaries of archived finals and diagnostics."""
import csv
import hashlib
import io
import json
import math
from collections import Counter
from pathlib import Path

KEYS = (3, 6, 7, 10, 14, 17, 21)
NFL_SOURCE = "data/nfl/source/2026-09-03_nflverse_regular_games.csv"
NFL_SHA = "7ae62f72bd671365baeb214d06a4fc26353f10efc3e406544328660a8febf388"
GRID = "data/research/nfl_qb_margin_20261019/cover_diagnostics.json"
GRID_SHA = "cd1810d05c60676f7f45ab67d8a650b9d86db83dc3ca529b3f20449001d7e8b6"


def scope_issues(*, league, phase, week, scope, settlement, neutral, fbs_pair=None):
    """Check scope before grouping. No permission or model selection follows."""
    if league not in ("NFL", "CFB") or phase not in ("REG", "POST"):
        return ["UNKNOWN_LEAGUE_OR_PHASE"]
    issues = []
    if type(neutral) is not bool:
        issues.append("MISSING_NEUTRAL_DESIGNATION")
    if type(week) is not int or week < 1:
        issues.append("WEEK_UNRESOLVED")
    if league == "CFB" and fbs_pair is not True:
        issues.append("UNVERIFIED_FBS_PAIR")
    if phase == "POST":
        # Postseason weeks restart at 1 in some feeds. Never route by week.
        issues.append("NO_SEPARATE_POSTSEASON_VALIDATION")
        if scope != ("FBS_VS_FBS_POSTSEASON" if league == "CFB" else "NFL_POSTSEASON"):
            issues.append("REGULAR_SCOPE_CONFLICT")
    elif league == "CFB":
        expected = "FBS_VS_FBS_WEEK1" if week == 1 else "FBS_VS_FBS_WEEK2_PLUS"
        if scope != expected:
            issues.append("WEEK_SCOPE_CONFLICT")
    elif scope != "NFL_REGULAR":
        issues.append("NFL_SCOPE_CONFLICT")
    expected = "FULL_GAME_OT_REGULAR" if phase == "REG" else "FULL_GAME_OT_POSTSEASON"
    if settlement != expected:
        issues.append("SETTLEMENT_CONFLICT")
    return issues


def profile(finals, *, league, phase):
    """One reviewed cohort. Rows are (unique event ID, home final, away final)."""
    if league not in ("NFL", "CFB") or phase not in ("REG", "POST"):
        raise ValueError("unknown football scope")
    counts, seen = Counter(), set()
    for event, home, away in finals:
        if type(event) is not str or not event.strip() or event != event.strip() or event in seen:
            raise ValueError("missing or duplicate event")
        seen.add(event)
        if any(type(score) is not int or score < 0 for score in (home, away)):
            raise ValueError("require nonnegative integer final scores")
        if home == away and (league, phase) != ("NFL", "REG"):
            raise ValueError("unresolved final tie")
        counts[home - away] += 1
    if not seen:
        raise ValueError("empty cohort")
    return dict(league=league, phase=phase, n=len(seen), ties=counts[0],
                signed=dict(sorted(counts.items())),
                absolute={k: counts[-k] + counts[k] for k in KEYS},
                abs_over_21=sum(n for m, n in counts.items() if abs(m) > 21))


def audit_lattice(pairs, *, league, phase, source_product, reference_mean):
    """Check a retained complete finite margin PMF. Never transform or fit it."""
    if source_product != "final_margin" or league not in ("NFL", "CFB") or phase not in ("REG", "POST"):
        raise ValueError("unsupported product or scope")
    if type(reference_mean) not in (int, float) or not math.isfinite(reference_mean):
        raise ValueError("invalid declared mean")
    mass = {}
    for m, p in pairs:
        if type(m) is not int or m in mass:
            raise ValueError("require unique integer support")
        if type(p) not in (int, float) or not 0 <= p <= 1:
            raise ValueError("invalid mass")
        mass[m] = p
    if abs(math.fsum(mass.values()) - 1) > 1e-12:
        raise ValueError("incomplete mass")
    if mass.get(0, 0) > 0 and (league, phase) != ("NFL", "REG"):
        raise ValueError("illegal final tie mass")
    delta = math.fsum(m * p for m, p in mass.items()) - reference_mean
    return dict(mean_shift=delta, preserves_mean=abs(delta) <= 1e-10,
                tie_mass=mass.get(0, 0),
                key_mass={k: mass.get(-k, 0) + mass.get(k, 0) for k in KEYS},
                tail_mass=math.fsum(p for m, p in mass.items() if abs(m) > 21))


def compare_grid(cohort, rows):
    """Reconcile archived integer push rows with final home-minus-away counts."""
    if (cohort["league"], cohort["phase"]) != ("NFL", "REG"):
        raise ValueError("NFL regular archive only")
    signed = {}
    for row in rows:
        h = row["home_handicap"]
        if type(h) not in (float, int) or not math.isfinite(h):
            raise ValueError("invalid archive grid point")
        if h != int(h):
            continue
        m = -int(h)
        obs, estimate = row["observed_push_rate"], row["predicted_push_rate"]
        if any(type(v) not in (int, float) or not 0 <= v <= 1 for v in (obs, estimate)):
            raise ValueError("invalid archive frequency")
        if (m in signed or row["events"] != cohort["n"] or
                abs(obs * cohort["n"] - cohort["signed"].get(m, 0)) > 1e-9):
            raise ValueError("archive denominator, sign or count conflict")
        signed[m] = estimate
    if set(signed) != {0, 3, -3, 7, -7, 10, -10, 14, -14} or math.fsum(signed.values()) > 1 + 1e-12:
        raise ValueError("archive grid missing or inconsistent")
    return dict(signed=signed, absolute={k: signed[k] + signed[-k] if k in signed else None
                                         for k in KEYS})


def _checked(root, name, pin):
    data = (Path(root) / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != pin:
        raise ValueError("archive digest mismatch: " + name)
    return data.decode("utf-8")


def archived_nfl(root):
    """Pinned score-only schedule plus already reported 2023–25 diagnostics."""
    rows = csv.DictReader(io.StringIO(_checked(root, NFL_SOURCE, NFL_SHA)))
    seasons = {year: [] for year in range(2019, 2026)}
    for row in rows:
        year = int(row["season"])
        if year not in seasons:
            continue
        if row["game_type"] != "REG":
            raise ValueError("phase mismatch")
        seasons[year].append((row["game_id"], int(row["home_score"]), int(row["away_score"])))
    def summarize(years):
        return profile((r for y in years for r in seasons[y]), league="NFL", phase="REG")
    full = summarize(seasons)
    later = summarize(range(2023, 2026))
    if (full["n"], later["n"]) != (1871, 816):
        raise ValueError("unexpected cohort")
    grid = json.loads(_checked(root, GRID, GRID_SHA))
    if grid["line_role"] != "FIXED_DIAGNOSTIC_GRID_NOT_OBSERVED_MARKET":
        raise ValueError("unexpected archive type")
    return dict(version="football.support.audit.v1", disposition="HOLD",
                source_sha256=NFL_SHA, grid_sha256=GRID_SHA,
                annual={y: summarize([y]) for y in seasons}, full=full, later=later,
                archived_2023_25={model: compare_grid(later, values["by_home_handicap"])
                                  for model, values in grid["summaries"].items()})


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_root", type=Path)
    print(json.dumps(archived_nfl(parser.parse_args().archive_root), indent=2, allow_nan=False))

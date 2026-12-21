"""Paired date bootstrap conditional on overlapping training histories.

A small number of dates limits precision. No nested refits or automatic
promotion. Pass the entire predeclared family in one call for BH correction.
"""
from collections import defaultdict
from datetime import date
from random import Random
from statistics import mean
from zoneinfo import ZoneInfo

from .scoring import brier_skill_score, crps_discrete, crps_for_ensemble, score_breakdown
from .select_pick import (
    bh, fit, logit, blend_logit, is_approved, issue_clock, instant, valid_line,
)

PACIFIC = ZoneInfo("America/Los_Angeles")


def _groups(ledger):
    groups = defaultdict(dict)
    seen, games = set(), {}
    revisions = defaultdict(int)
    for r in ledger:
        key = r["league"], r["market_type"], r["model_id"], r["settlement_id"]
        if "model_version" in r:
            key += (r["model_version"],)
        game, snapshot = r["event_id"], r["snapshot_hash"]
        identity = key, game, snapshot
        if not all(isinstance(v, str) and v and v.strip() == v
                   for v in (*key, game, snapshot, r["side"])):
            raise ValueError("Missing identity")
        sides = ("over", "under") if key[1] == "TOTAL" else ("away", "home")
        if (r["side"] not in sides or not valid_line(key[1], r.get("line"))
                or key[0] != key[0].upper()):
            raise ValueError("Invalid market contract")
        issued, start = issue_clock(r)
        resolved = instant(r["resolved_at"])
        day, end = issued.astimezone(PACIFIC).date(), resolved.astimezone(PACIFIC).date()
        if (identity in seen or resolved <= start or
                games.setdefault((key[0], game), start) != start or
                day != date.fromisoformat(r["date"]) or end != date.fromisoformat(r["resolved_on"])
                or type(r["outcome"]) is not int or r["outcome"] not in (0, 1)):
            raise ValueError("Invalid binary ledger, time, event or snapshot")
        seen.add(identity)
        a = logit(r["fair_prob"])
        point = a, logit(r["model_prob"])-a, r["outcome"]
        # A new hash or refreshed price is not a new independent decision.
        # Keep revisions in the source ledger, use the earliest issue for gates.
        old = groups[key].get(game)
        if old is not None:
            revisions[key] += 1
            if (issued, snapshot) >= (old[0], old[3]["snapshot_hash"]):
                continue
        groups[key][game] = issued, day, end, r, point
    return groups, revisions


def _summarize(sample):
    return mean(x[1] for x in sample), sum(x[2] for x in sample)/sum(x[3] for x in sample)


def run_oos_lambda_audit(ledger, *, first_test_date, n_boot=1999, seed=20261220, prospective=False):
    if type(n_boot) is not int or n_boot < 99:
        raise ValueError("Insufficient resamples")
    start = date.fromisoformat(first_test_date)
    groups, revisions = _groups(ledger)
    stats, predictions = [], []
    for key, by_game in sorted(groups.items()):
        rows = [by_game[g][1:] for g in sorted(by_game)]
        folds = []
        warmup = []
        offset = len(predictions)
        for day in sorted({d for d, *_ in rows if d >= start}):
            train = [point for d, end, _, point in rows if d < day and end < day]
            if prospective and not train:
                # No earlier resolved date yet. Never score a market fallback.
                warmup.append(day.isoformat())
                continue
            weight = fit(train)
            # Preserve dates without a fit as market-only diagnostics.
            w = 0. if weight is None else min(1., max(0., weight))
            losses = []
            for d, _, r, (_, _, y) in rows:
                if d != day:
                    continue
                fair = r["fair_prob"]
                p = blend_logit(r["model_prob"], fair, w) if w else fair
                delta = (p-y)**2-(fair-y)**2
                losses.append(delta)
                predictions.append(dict(r, lam_deploy=w, prediction=p, brier_delta=delta,
                                        train_rows=len(train), fit_available=weight is not None,
                                        brier_native=(r["model_prob"]-y)**2, brier_fair=(fair-y)**2,
                                        brier_blend=(p-y)**2, brier_no_skill=.25))
            folds.append((day.isoformat(), w, sum(losses), len(losses), weight is not None))
        lam, delta = _summarize(folds) if folds else (None, None)
        lo, hi, pval = None, None, 1.
        if len(folds) > 1:
            rng = Random(seed)
            pairs = [_summarize(rng.choices(folds, k=len(folds))) for _ in range(n_boot)]
            lo = sorted(x for x, _ in pairs)[int(.025*(n_boot-1))]
            hi = sorted(y for _, y in pairs)[-1-int(.025*(n_boot-1))]
            # A zero-variance bootstrap cannot identify a sampling tail.
            if min(y for _, y in pairs) < max(y for _, y in pairs) and all(x[4] for x in folds):
                pval = (1+sum(y-delta <= delta for _, y in pairs))/(n_boot+1)
        n = sum(x[3] for x in folds)
        scores = score_breakdown(predictions[offset:], n_boot=n_boot, seed=seed)
        skill = scores["blend"]["bss_vs_fair"] if scores else {}
        stats.append(dict(scores=scores, oos_bss=skill.get("bss"),
                          oos_bss_ci_lo=skill.get("ci_lo"), oos_bss_ci_hi=skill.get("ci_hi"),
                          league=key[0], market_type=key[1], model_id=key[2], settlement_id=key[3],
                          model_version=key[4] if len(key)>4 else None, training_only_dates=warmup,
                          n_picks=n, n_games=n, revisions=revisions[key], n_dates=len(folds),
                          lam_hat=lam, lam_fold_ci_lo=lo, brier_d_ci_hi=hi, oos_brier_delta=delta,
                          p_value=pval, lam_by_date={x[0]:x[1] for x in folds},
                          unavailable_dates=[x[0] for x in folds if not x[4]]))
    passes = bh({i:s["p_value"] for i, s in enumerate(stats)})
    for i, s in enumerate(stats):
        s["bh_pass"] = passes[i]
        s["approved"] = is_approved(**{k:s[k] for k in (
            "n_picks", "n_games", "lam_hat", "lam_fold_ci_lo", "brier_d_ci_hi", "oos_brier_delta", "bh_pass")})
    return stats, predictions


def audit_retained(ledger, *, first_test_date):
    """Hosted diagnostic for already verified receipts. Never creates eligibility."""
    report = dict(status="HOLD", action=False, official_units=0, buckets=[], predictions=[])
    rows = list(ledger)
    report["input_rows"] = len(rows)
    if not rows:
        return dict(report, reason="NO_ELIGIBLE_LEDGER")
    try:
        stats, predictions = run_oos_lambda_audit(rows, first_test_date=first_test_date)
    except (TypeError, KeyError, ValueError, OverflowError):
        return dict(report, reason="INVALID_LEDGER")
    return dict(report, reason="RESEARCH_ONLY", buckets=stats, predictions=predictions)

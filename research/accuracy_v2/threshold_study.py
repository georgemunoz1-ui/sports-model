"""Fixed NFL screens, paired loss by season and week. Descriptive only."""
import os
import numpy as np

from .quarantine import model_moments, decompose_quarantine_gap

SEED = 207
DRAWS = 5000


def flags(delta, ratio):
    if not np.isfinite(delta) or (ratio is not None and
                                  (not np.isfinite(ratio) or ratio <= 0)):
        raise ValueError("INVALID_SCREEN_INPUT")
    d = abs(delta)
    return dict(mu35=d >= 3.5, mu40=d >= 4, mu35_to_lt40=3.5 <= d < 4,
                wide=None if ratio is None else ratio >= 1.20,
                narrow=None if ratio is None else ratio <= 1/1.20)


def summarize(rows):
    """Compare flagged and remaining decisions, excluding missing proxy from both."""
    if not rows or len({r["game_id"] for r in rows}) != len(rows):
        raise ValueError("EMPTY_OR_DUPLICATE_GAME")
    blocks = sorted({(r["season"], r["week"]) for r in rows})
    index = {b:i for i,b in enumerate(blocks)}
    rng = np.random.default_rng(SEED)
    resamples = []
    for season in sorted({b[0] for b in blocks}):
        ids = [index[b] for b in blocks if b[0] == season]
        resamples.append(rng.choice(ids, size=(DRAWS, len(ids))))
    draw = np.concatenate(resamples, axis=1)
    out = {}
    labels = [flags(r["delta_mu"], r["sigma_ratio"]) for r in rows]
    for name in labels[0]:
        # Columns give count, native minus archive ML Brier, margin AE gap and squared standardized residual.
        bins = np.zeros((2, len(blocks), 4))
        for r, label in zip(rows, labels):
            if label[name] is None:
                continue
            i = index[r["season"], r["week"]]
            bins[int(label[name]), i] += [1, r["db"], r["dae"], r["z2"]]
        groups, samples = {}, []
        for key, group in zip(("rest", "flag"), bins):
            n, db, dae, z2 = group.sum(axis=0)
            weeks = int(np.count_nonzero(group[:, 0]))
            groups[key] = dict(n=int(n), weeks=weeks, db=float(db/n) if n else None,
                               dae=float(dae/n) if n else None,
                               rms_z=float(np.sqrt(z2/n)) if n else None)
            counts, scores = group[:, 0][draw].sum(axis=1), group[:, 1][draw].sum(axis=1)
            sample = np.divide(scores, counts, out=np.full(DRAWS, np.nan), where=counts > 0)
            groups[key]["db95"] = (np.quantile(sample, [.025, .975]).tolist()
                                   if weeks > 1 and np.isfinite(sample).all() else None)
            samples.append(sample)
        contrast = samples[1] - samples[0]
        groups["contrast95"] = (np.quantile(contrast, [.025, .975]).tolist()
                                if all(g["db95"] is not None for g in groups.values()) else None)
        groups["unidentified"] = len(rows) - sum(int(g[:, 0].sum()) for g in bins)
        out[name] = groups
    return out


def report():
    if os.getenv("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Hosted archive only")
    from . import empirical, validation as v
    archive = empirical.nfl_rows()
    native, ties = {}, []
    for year in range(2023, 2026):
        test, pool, tie, _ = v._fold(archive, year)
        for r in test:
            if not r["home_margin"]:
                ties.append(r["game_id"])
                continue
            pred = {k:r[k] for k in ("pred_margin", "pred_total", "p_home")}
            margin, _, w = v._score_law(pred, pool, tie)
            native[r["game_id"]] = (r, *model_moments(-margin, w))
    lines = v._lines()
    refs = v._recorded_reference(empirical._csv(empirical.SCORES))
    rows = []
    for game, (r, mu, sd) in native.items():
        p, q = 1-r["p_home"], 1-refs[game, "moneyline"]
        line = -lines[game]["spread"]
        obs = -r["home_margin"]
        y = int(obs > 0)
        bridge = decompose_quarantine_gap(mu, sd, line, p, q)
        rows.append(dict(game_id=game, season=r["season"], week=r["week"],
                         delta_mu=bridge["delta_mu"], sigma_ratio=bridge["sigma_ratio"],
                         db=(p-y)**2 - (q-y)**2, dae=abs(mu-obs) - abs(line-obs),
                         z2=((obs-mu)/sd)**2, large=abs(bridge["gap_pp"]) >= 12-1e-13))
    groups = {str(year):[r for r in rows if r["season"] == year] for year in range(2023, 2026)}
    groups.update(all_decided=rows, gap12=[r for r in rows if r["large"]])
    return dict(status="REUSED_HISTORY_DESCRIPTIVE_ONLY", action_authority=False,
                market_overlay=False, publication_eligible=False, official_units=0, prospective=False, regulation_sd=None,
                seed=SEED, week_resamples=DRAWS, excluded_ml_ties=ties,
                pins={k:empirical.PINS[k] for k in (empirical.OOF, empirical.SCORES)},
                cohorts={k:summarize(records) for k,records in groups.items()})

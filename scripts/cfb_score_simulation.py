"""Market-blind Division I score research. Paired errors come only from earlier held-out weeks."""

import datetime as dt
import hashlib
import json
import numpy as np
from collections import Counter
from scipy.sparse import csr_matrix
from sklearn.linear_model import Ridge

from scripts.cfb_slate_sources import clock, PACIFIC

MODEL = "cfb.division_i.opponent_adjusted_paired_scores.v1.research"


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def fit_scores(events, day, cutoff):
    # Exclude target-day results even on a late refresh. Only verified decisive finals enter the fit.
    rows = sorted(
        (
            r
            for r in events
            if r["final"]
            and not r["conflict"]
            and r.get("home_score") is not None
            and r.get("away_score") is not None
            and r["home_score"] != r["away_score"]
            and clock(r["kickoff"]) < cutoff
            and clock(r["kickoff"]).astimezone(PACIFIC).date() < day
        ),
        key=lambda r: (r["kickoff"], r["id"]),
    )
    index = {
        tid: i
        for i, tid in enumerate(sorted({r[s] for r in rows for s in ("away", "home")}))
    }
    size = len(index)
    counts = Counter(r[s] for r in rows for s in ("away", "home"))

    def design(fixtures):
        axes, cols, values = [], [], []
        for i, r in enumerate(fixtures):
            for j, (side, other) in enumerate((("home", "away"), ("away", "home"))):
                effects = [(2 * size, (1 - 2 * j) * int(not r["neutral"]))]
                if r[side] in index:
                    effects.append((index[r[side]], 1))
                if r[other] in index:
                    effects.append((size + index[r[other]], 1))
                for col, value in effects:
                    axes.append(2 * i + j)
                    cols.append(col)
                    values.append(value)
        return csr_matrix(
            (values, (axes, cols)), shape=(2 * len(fixtures), 2 * size + 1)
        )

    if not rows:
        raise ValueError("NO_TRAINING_FINALS")
    matrix = design(rows)
    scores = np.array([[r["home_score"], r["away_score"]] for r in rows])
    weeks = np.array([clock(r["kickoff"]).date().toordinal() // 7 for r in rows])
    errors = []
    for week in np.unique(weeks)[-5:]:
        earlier, heldout = weeks < week, weeks == week
        if earlier.any():
            reg = Ridge(alpha=5, solver="lsqr").fit(
                matrix[earlier.repeat(2)], scores[earlier].ravel()
            )
            errors.extend(
                scores[heldout] - reg.predict(matrix[heldout.repeat(2)]).reshape(-1, 2)
            )
    if not errors:
        raise ValueError("NO_PRIOR_HOLDOUT_RESIDUALS")
    model = Ridge(alpha=5, solver="lsqr").fit(matrix, scores.ravel())
    state = digest(
        [
            MODEL,
            [
                (
                    r["id"],
                    r["kickoff"],
                    r["home"],
                    r["away"],
                    r["neutral"],
                    r["home_score"],
                    r["away_score"],
                )
                for r in rows
            ],
        ]
    )
    errors = np.asarray(errors)

    def simulate(event, n):
        mean = model.predict(design([event]))
        support = np.maximum(0, np.rint(mean + errors)).astype("<i2")
        support = support[support[:, 0] != support[:, 1]]
        if not len(support):
            raise ValueError("EMPTY_DECISIVE_SUPPORT")
        seed = int(
            digest(
                [state, event["id"], event["home"], event["away"], event["neutral"], n]
            )[:16],
            16,
        )
        draws = support[np.random.default_rng(seed).integers(len(support), size=n)]
        return draws, dict(
            model=MODEL,
            state_sha256=state,
            seed=seed,
            residual_count=len(errors),
            team_history_counts=[counts[event["home"]], counts[event["away"]]],
            cold_start=event["home"] not in index or event["away"] not in index,
            home_win=float(np.mean(support[:, 0] > support[:, 1])),
            mean_score=support.mean(axis=0).tolist(),
        )

    return simulate

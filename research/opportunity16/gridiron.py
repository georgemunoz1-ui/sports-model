"""Hosted historical NFL availability sensitivity. Run after nfl_props.run(out)."""
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from time import sleep
from urllib.request import urlopen

import numpy as np
import pandas as pd

import nfl_props as base


def injury_file(year, sources):
    url = base.ROOT + f"injuries/injuries_{year}.csv"
    for attempt in range(3):
        try:
            with urlopen(url, timeout=60) as response:
                data = response.read()
                modified = response.headers.get("Last-Modified")
            break
        except OSError:
            if attempt == 2:
                raise
            sleep(2 ** attempt)
    frame = pd.read_csv(BytesIO(data), low_memory=False)
    sources.append(dict(url=url, sha256=sha256(data).hexdigest(), size=len(data),
                        retrieved=pd.Timestamp.now(tz="UTC").isoformat(), modified=modified,
                        rows=len(frame), timestamp_field="date_modified" in frame))
    if "date_modified" not in frame:
        return None
    frame = frame.loc[(frame.season == year) & (frame.game_type == "REG")].copy()
    frame["stamp"] = pd.to_datetime(frame.date_modified, utc=True, errors="coerce")
    return frame


def simulate(receipt, vacated):
    # Preserve role bootstrap vectors and common random numbers. Tilt toward
    # larger prior counts only on opportunity channels affected by a vacancy.
    vectors = np.asarray(receipt.vectors, dtype="<i4")
    snaps = np.asarray(receipt.shares)
    age = np.arange(len(snaps))[::-1]
    role = np.exp2(-age / 4 - 2 * np.abs(snaps - snaps[-3:].mean()))
    counts = vectors[:, [0, 2]]
    relative = (counts - counts.mean(axis=0)) / np.maximum(counts.std(axis=0), 1.)
    shift = np.clip(relative, -2., 2.) @ vacated
    trial = role * np.exp2(np.clip(shift, -1., 1.))
    uniforms = np.random.Generator(np.random.PCG64(int(receipt.seed_hex, 16))).random(base.N)

    def sample(weights):
        cdf = weights.cumsum()
        return vectors[np.searchsorted(cdf / cdf[-1], uniforms, side="right")]

    if sha256(sample(role).tobytes()).hexdigest() != receipt.recent_role:
        raise ValueError("prior role draw mismatch")
    return sample(trial)


def summarize(frame):
    summary = []
    for year in ["all", *sorted(frame.season.unique())]:
        subset = frame if year == "all" else frame[frame.season == year]
        for market, g in subset.groupby("market"):
            row = dict(league="NFL", season=year, market=market, threshold=g.threshold.iloc[0],
                       n=len(g), games=g.game_id.nunique(), players=g.player_id.nunique(),
                       changed_p=int((g.baseline_p != g.adjusted_p).sum()),
                       hit_rate=(g.actual > g.threshold).mean(), status="HOLD")
            for metric in ["p", *base.SCORES]:
                a, b = "baseline_" + metric, "adjusted_" + metric
                delta = g[b] - g[a]
                row[a], row[b], row["delta_" + metric] = g[a].mean(), g[b].mean(), delta.mean()
                sums = (delta - delta.mean()).groupby(g.game_id).sum()
                m = len(sums)
                row["cluster_se_" + metric] = (np.sqrt(sums.pow(2).sum() * m / (m - 1))
                                               / len(g) if m > 1 else np.nan)
            summary.append(row)
    return pd.DataFrame(summary)


def run(out: Path):
    out = Path(out)
    original = json.loads((out / "manifest.json").read_text())
    hashes = {s["url"]: s["sha256"] for s in original["sources"]}
    frame = pd.read_parquet(out / "scores.parquet")
    receipts = pd.read_parquet(out / "draw_receipts.parquet").set_index(base.KEY, verify_integrity=True)
    sources, audits, exclusions, rows = [], [], {}, []
    for year in (2023, 2024, 2025):
        scores = frame.loc[frame.season == year]
        checks = Counter()
        exclusions[str(year)] = checks
        groups = scores.groupby(base.KEY, sort=False)
        reports = injury_file(year, sources)
        if reports is None:
            checks["no_report_timestamp"] = groups.ngroups
            continue
        stats = base.season_data(year, sources, audits)
        for source in sources[-2:]:
            if hashes.get(source["url"]) != source["sha256"]:
                raise ValueError("nflverse changed during paired run")
        # The forecast team is inferred only from the player's preceding game.
        prior_team = stats.set_index(["player_id", "date"], verify_integrity=True).team.to_dict()
        team_games = {}
        for (team, day), team_game in stats.groupby(["team", "date"]):
            team_games.setdefault(team, []).append((day, team_game))
        by_week = dict(tuple(reports.groupby(["team", "week"])))
        contexts = {}
        for (game, player), group in groups:
            r = group.iloc[0]
            team = prior_team.get((player, r.last_input))
            if team is None or team not in game.split("_")[2:]:
                checks["no_same_season_prior_team_in_game"] += 1
                continue
            key = (game, team, r.prior_position)
            if key not in contexts:
                # Conservative cutoff before the start of the UTC game date.
                cutoff = r.date.tz_localize("UTC")
                week = int(game.split("_")[1])
                report = by_week.get((team, week))
                past = [(day, g) for day, g in team_games[team] if day < r.date][-3:]
                if len(past) < 3:
                    contexts[key] = "under_three_prior_team_games"
                elif report is None:
                    contexts[key] = "no_team_week_report"
                else:
                    valid = report.loc[report.stamp.ge(cutoff - pd.Timedelta(days=7))
                                       & report.stamp.lt(cutoff) & report.gsis_id.notna()]
                    if valid.empty:
                        contexts[key] = "no_timely_report"
                    else:
                        latest = valid.sort_values("stamp").drop_duplicates("gsis_id", keep="last")
                        absent = latest.loc[latest.report_status == "Out"].set_index("gsis_id")
                        last = past[-1][1]
                        peers = last.loc[last.position == r.prior_position, "player_id"]
                        lost = sorted(set(peers).intersection(absent.index))
                        prior = pd.concat([g for _, g in past])
                        counts = prior.groupby("player_id")[["carries", "targets"]].sum()
                        total = counts.loc[list(peers)].sum().to_numpy(float)
                        missing = counts.loc[lost].sum().to_numpy(float)
                        fraction = missing / np.maximum(total, 1.)
                        if r.prior_position != "RB":
                            fraction[0] = 0
                        contexts[key] = (past[-1][0], lost, fraction, absent.loc[lost, "stamp"].max())
            context = contexts[key]
            if isinstance(context, str):
                checks[context] += 1
                continue
            previous, lost, fraction, stamp = context
            if r.last_input != previous:
                checks["not_in_previous_team_game"] += 1
                continue
            if player in lost:
                checks["self_out"] += 1
                continue
            if not fraction.any():
                checks["no_timely_same_position_vacated_volume"] += 1
                continue
            receipt = receipts.loc[(game, player)]
            if max(receipt.prior_ids) >= r.date.date().isoformat() or stamp >= r.date.tz_localize("UTC"):
                raise ValueError("nonhistorical input")
            draws = simulate(receipt, fraction)
            actual = group.set_index("stat").actual.reindex(base.STATS).to_numpy(float)
            trial = dict(zip(["p", *base.SCORES], base.score(draws, actual)))
            digest = sha256(draws.tobytes()).hexdigest()
            for observation in group.itertuples():
                j = base.STATS.index(observation.stat)
                fields = {}
                for metric, values in trial.items():
                    fields["baseline_" + metric] = getattr(observation, "recent_role_" + metric)
                    fields["adjusted_" + metric] = values[j]
                rows.append(dict(season=year, game_id=game, player_id=player, team=team,
                                 market=observation.stat, threshold=observation.threshold,
                                 actual=observation.actual, date=r.date, prior_position=r.prior_position,
                                 last_input=previous, last_out_stamp=stamp, out_ids="|".join(lost),
                                 carry_share=fraction[0], target_share=fraction[1],
                                 adjusted_digest=digest, **fields))
            checks["included"] += 1
        if sum(checks.values()) != groups.ngroups:
            raise ValueError("unaccounted appearance")
    paired = pd.DataFrame(rows)
    if paired.empty:
        raise ValueError("no eligible historical NFL pairs")
    paired.to_parquet(out / "availability_scores.parquet", index=False, compression="zstd")
    summarize(paired).to_csv(out / "paired.csv", index=False)
    meta = dict(
        status="HOLD", sources=sources, audit=audits, player_game_counts=exclusions,
        code_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        parent_sha256=sha256((out / "manifest.json").read_bytes()).hexdigest(),
        scope="Historical only, no live slate. Revised nflverse. Positive offensive snaps conditional as in parent. Not a point-in-time archive or participation forecast.",
        eligibility="Prior team playing, prior game participant, 3 prior REG team games same season. Latest available Out within 7 days before 00 UTC of game date, same team-week and prior position, appeared previous team game. Missing or late reports are not healthy labels.",
        method="For each opportunity, sum trailing 3 game counts of Out peers divided by counts of prior game position cohort. Ignore carries outside RB. Multiply recent_role weights by 2 raised to clipped [-1,1] sum of shares times prior count z-scores (SD floor 1, clip +/-2). Fixed heuristic, no fit or team conservation. Same vectors and uniforms, baseline digest verified.",
        inference="Adjusted minus baseline on exposed player-games only. Lower loss favors adjustment. Game-cluster SE does not account for serial dependence or multiple tests. Repeated players, selection, trades and revised reports can bias estimates. No causal claim.")
    (out / "availability_manifest.json").write_text(json.dumps(meta, indent=2) + "\n")

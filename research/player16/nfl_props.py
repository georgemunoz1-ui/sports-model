"""Held historical diagnostic only. Current revisions, no prospective claims."""
from collections import defaultdict, deque
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import time
from urllib.request import urlopen

import numpy as np
import pandas as pd
import pyarrow

ROOT = "https://github.com/nflverse/nflverse-data/releases/download/"
SEED, N = 16122026, 1024
STATS = ["carries", "rushing_yards", "targets", "receptions", "receiving_yards"]
CUTS = np.array([9.5, 49.5, 4.5, 3.5, 39.5])
KEY = ["game_id", "player_id"]
ARMS = ["last12", "recent_role"]
SCORES = ["brier", "log_loss", "crps"]


def fetch(asset, fields, receipts):
    url = ROOT + asset + ".parquet"
    for attempt in range(3):
        try:
            with urlopen(url, timeout=60) as response:
                data = response.read()
                modified = response.headers.get("Last-Modified")
            break
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    receipts.append(dict(url=url, sha256=sha256(data).hexdigest(), size=len(data),
                         modified=modified, retrieved=datetime.now(timezone.utc).isoformat()))
    return pd.read_parquet(BytesIO(data), columns=fields, engine="pyarrow")


def season_data(year, receipts, audits):
    snaps = fetch(f"snap_counts/snap_counts_new_{year}",
                  ["game_id", "gsis_id", "pfr_game_id", "game_type", "position",
                   "team", "offense_snaps", "offense_pct"], receipts)
    stats = fetch(f"stats_player/stats_player_week_{year}",
                  KEY + ["season_type", "team"] + STATS, receipts)
    snaps = snaps.loc[(snaps.game_type == "REG") & (snaps.offense_snaps > 0)].rename(
        columns={"gsis_id": "player_id"})
    stats = stats.loc[stats.season_type == "REG"]
    valid = snaps.player_id.fillna("").str.match(r"^\d{2}-\d{7}$")
    audit = dict(season=year, unmatched_id=int((~valid).sum()), snap_rows=len(snaps))
    snaps = snaps.loc[valid].copy()
    snaps["date"] = pd.to_datetime(snaps.pfr_game_id.str[:8], format="%Y%m%d")
    if snaps.date.isna().any() or not snaps.offense_pct.between(0, 1).all():
        raise ValueError(f"{year} missing date or snap share")
    # Only impute no counting stats where both feeds cover the team-game.
    coverage = stats.loc[(stats.carries + stats.targets) > 0, ["game_id", "team"]].drop_duplicates()
    joined = snaps.merge(coverage, on=["game_id", "team"], validate="m:1")
    audit["excluded_no_team_coverage"] = len(snaps) - len(joined)
    stats = stats.dropna(subset=KEY)
    dup = joined.duplicated(KEY, keep=False)
    audit["excluded_duplicate_snaps"] = int(dup.sum())
    joined = joined.loc[~dup].merge(stats[KEY + STATS], how="left", on=KEY,
                                    validate="1:1", indicator=True)
    absent = joined["_merge"] == "left_only"
    audit["zero_imputed_absent_stat_rows"] = int(absent.sum())
    joined.loc[absent, STATS] = 0
    joined = joined.dropna(subset=STATS)
    audit["usable"] = len(joined)
    audit["games"] = joined.game_id.nunique()
    if audit["games"] < 260 or absent.mean() > .95:
        raise ValueError(f"incomplete NFL data {audit}")
    audits.append(audit)
    joined["season"] = year
    return joined


def score(draws, actual):
    # Empirical CRPS via sorted order statistics, in original stat units.
    ordered = np.sort(draws, axis=0).astype(float)
    weights = (2 * np.arange(N) + 1 - N) / N**2
    crps = np.abs(ordered - actual).mean(axis=0) - weights @ ordered
    p = ((draws > CUTS).sum(axis=0) + .5) / (N + 1)
    hit = actual > CUTS
    return p, (p - hit)**2, -np.log(np.where(hit, p, 1 - p)), crps


def summarize(frame):
    rows = []
    for year in ["all", 2023, 2024, 2025]:
        sample = frame if year == "all" else frame[frame.season == year]
        for stat, g in sample.groupby("stat"):
            row = dict(league="NFL", season=year, stat=stat, threshold=g.threshold.iloc[0],
                       games=g.game_id.nunique(), players=g.player_id.nunique(),
                       observations=len(g), hit_rate=(g.actual > g.threshold).mean(),
                       status="HOLD")
            for arm in ARMS:
                row[arm + "_p"] = g[arm + "_p"].mean()
            for metric in SCORES:
                base, trial = [arm + "_" + metric for arm in ARMS]
                row[base], row[trial] = g[base].mean(), g[trial].mean()
                d = g[trial] - g[base]
                # Paired player-weighted mean with game-cluster sandwich SE.
                sums = (d - d.mean()).groupby(g.game_id).sum()
                m = len(sums)
                row["delta_" + metric] = d.mean()
                row["cluster_se_" + metric] = np.sqrt((sums**2).sum() * m / (m-1)) / len(g)
            rows.append(row)
    return pd.DataFrame(rows)


def run(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    receipts, audits = [], []
    raw = pd.concat([season_data(y, receipts, audits) for y in range(2022, 2026)])
    raw = raw.sort_values(["date", "game_id", "player_id"])
    if raw.duplicated(["date", "player_id"]).any():
        raise ValueError("ambiguous same-day appearance")
    histories = defaultdict(lambda: deque(maxlen=12))
    results, replay = [], []
    for r in raw.itertuples(index=False):
        history = histories[r.player_id]
        actual = np.asarray([getattr(r, k) for k in STATS], dtype="<i4")
        if r.season >= 2023 and len(history) >= 6:
            previous, pos, _, _ = history[-1]
            if previous >= r.date:
                raise ValueError("invalid cutoff")
            if pos in {"RB", "WR", "TE"} and (r.date - previous).days <= 365:
                values = np.stack([h[3] for h in history])
                shares = np.asarray([h[2] for h in history])
                majority = int((shares >= .5).sum())
                # Same uniforms for both arms. Resample whole appearance vectors,
                # preserving opportunities, zeros and yardage dependence.
                key = f"{SEED}/{r.game_id}/{r.player_id}"
                seed = sha256(key.encode()).hexdigest()[:16]
                u = np.random.Generator(np.random.PCG64(int(seed, 16))).random(N)
                age = np.arange(len(history))[::-1]
                role = np.exp2(-age / 4 - 2 * np.abs(shares - shares[-3:].mean()))
                columns = {}
                receipt = dict(game_id=r.game_id, player_id=r.player_id, seed_hex=seed,
                               prior_ids=[h[0].date().isoformat() for h in history],
                               shares=shares.tolist(), vectors=values.tolist())
                for arm, w in zip(ARMS, [np.ones(len(history)), role]):
                    cdf = w.cumsum()
                    draws = values[np.searchsorted(cdf / cdf[-1], u, side="right")]
                    receipt[arm] = sha256(draws.astype("<i4").tobytes()).hexdigest()
                    for k, arr in zip(["p"] + SCORES, score(draws, actual)):
                        columns[arm + "_" + k] = arr
                replay.append(receipt)
                for j in ([0, 1, 2, 3, 4] if pos == "RB" else [2, 3, 4]):
                    results.append(dict(season=r.season, date=r.date, game_id=r.game_id,
                                        player_id=r.player_id, prior_position=pos,
                                        last_input=previous, prior_appearances=len(history),
                                        prior_half_snap_games=majority, stat=STATS[j],
                                        threshold=CUTS[j], actual=actual[j],
                                        **{k: v[j] for k, v in columns.items()}))
        history.append((r.date, r.position, float(r.offense_pct), actual))
    frame = pd.DataFrame(results)
    frame.to_parquet(out / "scores.parquet", compression="zstd", index=False)
    pd.DataFrame(replay).to_parquet(out / "draw_receipts.parquet", compression="zstd", index=False)
    summarize(frame).to_csv(out / "backtest.csv", index=False)
    metadata = dict(
        code_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
        numpy=np.__version__, pandas=pd.__version__, pyarrow=pyarrow.__version__,
        sources=receipts, audit=audits, seed=SEED, draws=N, order=STATS,
        thresholds=CUTS.tolist(), rng="PCG64, SHA256 prefix 16 hex of seed/game_id/player_id",
        digest="SHA256 of C-order little-endian int32 vectors per arm and appearance",
        scope="HOLD. Revised historical REG, 2022 warmup, 2023-25 rolling. Conditional on positive offensive snaps. No official starts, availability model or live fixtures.",
        cohort="Prior RB rush and receiving, WR/TE receiving. At least six prior appearances, latest within 365 days. Last 12 appearances across teams. Half snap means >=50%.",
        caveats="Absent stat rows on covered team-games treated as zeros. ID or coverage errors can bias results. No point-in-time archive. No team-level joint simulation.",
        method="Uniform paired-vector bootstrap vs recency and similarity to trailing three snap shares. Strictly greater than fixed threshold, Jeffreys half-count for binary scores. Natural logs. Empirical CRPS.",
        uncertainty="Trial minus baseline, negative favors trial. Game clusters alone do not address serial player dependence or multiple testing.")
    (out / "manifest.json").write_text(json.dumps(metadata, indent=2) + "\n")

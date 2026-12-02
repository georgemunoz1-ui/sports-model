"""Empirical basketball rest-of-game forecast from matching historical states."""

from collections import Counter
from models.common import discrete_research as D


def state_key(s, league):
    periods, minutes = (
        (2, 20) if league == "cbb" else (4, 12 if league == "nba" else 10)
    )
    period, seconds = s["period"], s["seconds_left_in_period"]
    if (
        type(period) is not int
        or period < 1
        or type(seconds) is not int
        or not 0 <= seconds <= 60 * (minutes if period <= periods else 5)
    ):
        raise ValueError("INVALID_GAME_CLOCK")
    side = s["possession"]
    if side not in ("HOME", "AWAY", "UNDETERMINED"):
        raise ValueError("INVALID_POSSESSION")
    for k in ("home_score", "away_score", "home_team_fouls", "away_team_fouls"):
        if type(s[k]) is not int or s[k] < 0:
            raise ValueError("INVALID_SCORE_OR_FOUL_COUNT")
    # Equality of margin ensures an archived non-tied final stays non-tied on transfer.
    return (
        period,
        seconds,
        side,
        s["home_score"] - s["away_score"],
        s["home_team_fouls"],
        s["away_team_fouls"],
        D.identity(s["home_rotation_state"], "HOME_ROTATION"),
        D.identity(s["away_rotation_state"], "AWAY_ROTATION"),
    )


def forecast(league, event_id, record, cutoff):
    if league not in ("cbb", "nba", "wnba"):
        raise ValueError("LIVE_BASKETBALL_STATE_REQUIRED")
    state = record["state"]
    target = state_key(state, league)
    historical = record["history"]
    if not historical or D.digest(historical) != record["history_sha256"]:
        raise ValueError("LIVE_HISTORY_BINDING")
    model = league + ".live.matched_state.v1.research"
    settlement = "FULL_GAME_INCLUDING_OVERTIME" if league == "cbb" else "FULL_GAME_OT"
    games = set()
    margins, totals = [], []
    for r in historical:
        if (
            r["event_id"] == event_id
            or r["league"] != league
            or r["settlement"] != settlement
        ):
            raise ValueError("LIVE_HISTORY_IDENTITY")
        if (
            not D.stamp(r["start"])
            <= D.stamp(r["observed"])
            < D.stamp(r["final_observed"])
            <= cutoff
        ):
            raise ValueError("LIVE_HISTORY_CLOCK")
        D.source_hash(r["state_sha256"])
        D.source_hash(r["final_sha256"])
        if state_key(r["state"], league) != target:
            continue
        if r["event_id"] in games:
            raise ValueError("DUPLICATE_LIVE_MATCH")
        games.add(r["event_id"])
        ends = []
        for team in ("home", "away"):
            field = team + "_score"
            final = r["final_" + field]
            if type(final) is not int or final < r["state"][field]:
                raise ValueError("INVALID_HISTORICAL_FINAL")
            ends.append(state[field] + final - r["state"][field])
        if ends[0] == ends[1]:
            raise ValueError("TIED_BASKETBALL_FINAL")
        margins.append(ends[0] - ends[1])
        totals.append(sum(ends))
    if not games:
        raise ValueError("NO_MATCHING_HISTORICAL_STATES")
    products = {}
    for key, values in (("margin", margins), ("total", totals)):
        if league == "cbb":
            counts = Counter(values)
            law = dict(
                league=league,
                product=key,
                model_id=model,
                settlement=settlement,
                support=sorted(counts),
                masses=[counts[v] / len(values) for v in sorted(counts)],
            )
            law["distribution_sha256"] = D.digest(law)
        else:
            law = D.make_distribution(
                values,
                [1] * len(values),
                league=league,
                product=key,
                model_id=model,
                settlement=settlement,
                provenance={"history_sha256": record["history_sha256"]},
            )
        products[key] = law
    return dict(
        model_id=model,
        matched_games=len(games),
        home_win_probability=sum(v > 0 for v in margins) / len(games),
        products=products,
        state=state,
        learning_status="RESEARCH_ONLY",
    )

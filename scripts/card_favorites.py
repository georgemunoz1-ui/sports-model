"""Resolve each winner column from its own saved probability subject."""

import math


def _prob(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("INVALID_WINNER_PROBABILITY")
    return value


def _bound(value, expected):
    if not math.isclose(_prob(value), expected, rel_tol=0, abs_tol=1e-12):
        raise ValueError("WINNER_PROBABILITY_BINDING_MISMATCH")


def _favorite(outcomes, probabilities):
    maximum = max(probabilities)
    tied = [name for name, p in zip(outcomes, probabilities, strict=True) if p == maximum]
    if len(tied) > 1:
        return f"{' / '.join(tied)} tied at {maximum:.1%} each"
    return f"{tied[0]} {maximum:.1%}"


def _binary(outcomes, first_p, missing):
    if first_p is None:
        return missing
    p = _prob(first_p)
    return _favorite(outcomes, (p, 1 - p))


def _soccer_vector(row, field):
    diagnostics = row.get("diagnostics") or {}
    vector = diagnostics.get(field)
    if vector is None:
        return None
    if (diagnostics.get("outcome_order") != ["away", "draw", "home"]
            or not isinstance(vector, list) or len(vector) != 3):
        raise ValueError("MLS_WINNER_OUTCOME_ORDER_OR_LENGTH")
    values = [_prob(v) for v in vector]
    if not math.isclose(math.fsum(values), 1, rel_tol=0, abs_tol=1e-9):
        raise ValueError("MLS_WINNER_PROBABILITY_MASS")
    return values


def verify_mls_draw_frequencies(row, away_win, draw, home_win):
    """Cross-check every saved 1X2 simulation frequency when the vector exists."""
    saved = _soccer_vector(row, "simulation_probabilities")
    if saved is not None:
        for recorded, observed in zip(saved, (away_win, draw, home_win), strict=True):
            _bound(recorded, observed)


def _soccer_cells(row, away, home):
    outcomes = (away, "Draw", home)
    analytic = _soccer_vector(row, "analytic_probabilities")
    simulation = _soccer_vector(row, "simulation_probabilities")
    winner = row.get("model_winner")
    if winner is not None:
        if winner not in outcomes:
            raise ValueError("MLS_WINNER_IDENTITY")
        index = outcomes.index(winner)
        if analytic is not None:
            if analytic[index] != max(analytic):
                raise ValueError("MLS_MODEL_FAVORITE_MISMATCH")
            if row.get("model_p") is not None:
                _bound(row["model_p"], analytic[index])
        if simulation is not None and row.get("sim_p") is not None:
            _bound(row["sim_p"], simulation[index])
    return tuple(_favorite(outcomes, vector) if vector is not None
                 else "Unavailable (three-way probabilities missing)"
                 for vector in (analytic, simulation))


def favorite_cells(league, row, stage_root, verified):
    """Return model and simulation favorites, independently oriented before rounding.

    The verified stage has already bound the parent card to its receipt and
    checked the simulation draws. All required winner fields travel in that
    card, even after the original draw directory is relocated.
    """
    if not verified:
        return ("Unavailable (unverified forecast)",) * 2
    away, home = row.get("away_team"), row.get("home_team")
    if any(not isinstance(n, str) or not n.strip() for n in (away, home)) or home == away:
        raise ValueError("WINNER_TEAM_IDENTITY")
    if league == "mls":
        return _soccer_cells(row, away, home)

    missing_model = "Unavailable (model probability missing)"
    missing_sim = "Unavailable (simulation probability missing)"
    if league == "cbb":
        return (_binary((home, away), row.get("p_home_win"), missing_model),
                _binary((home, away), row.get("p_home_win_sim"), missing_sim))

    if league not in {"cfb", "nfl", "nba", "wnba", "nhl", "mlb"}:
        raise ValueError("UNKNOWN_NATIVE_WINNER_PRODUCT")
    winner = row.get("model_winner")
    if winner is None:
        return ("Unavailable (probability subject missing)",) * 2
    if winner not in {home, away}:
        raise ValueError("WINNER_TEAM_IDENTITY")
    # Both saved scalars are for the named model winner. Each scalar can
    # independently determine a favorite only for a two-outcome product.
    outcomes = (winner, away if winner == home else home)
    model_p = row.get("model_p")
    if model_p is not None and _prob(model_p) < .5:
        raise ValueError("MODEL_FAVORITE_PROBABILITY_MISMATCH")
    sim_p = row.get("sim_p")
    # Current producers also retain home-oriented probabilities. Cross-check
    # the subject when available; MLB's analytic challenger is a different head.
    details = row.get("diagnostics") or {}
    model_home = details.get("home_win")
    if league == "nfl":
        model_home = (details.get("prediction") or {}).get("home_win")
    if league == "mlb" and row.get("probability_estimator") == "MONTE_CARLO_ONLY":
        model_home = details.get("sim_home_win")
    summary = row.get("simulation") or {}
    sim_home = (summary.get("binary") or summary).get("home_win_probability")
    for p, home_p in ((model_p, model_home), (sim_p, sim_home)):
        if p is not None and home_p is not None:
            _bound(home_p, _prob(p) if winner == home else 1 - _prob(p))
    model = _binary(outcomes, model_p, missing_model)
    sim = _binary(outcomes, sim_p, missing_sim)
    if league == "nfl":
        # The selected binary NFL winner head excludes ties from its target.
        model += " (decisive games)" if model_p is not None else ""
        sim += " (decisive games)" if sim_p is not None else ""
    if row.get("probability_estimator") == "MONTE_CARLO_ONLY" and model_p is not None:
        model += " (simulation-based model)"
    return model, sim

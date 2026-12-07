"""Market-blind shadow projections and downstream comparisons for a frozen card."""

import hashlib
import json
import math

import numpy as np
from datetime import datetime, timezone
from pathlib import Path

from models.common import discrete_research as D
from models.current import common
from models.current.linear import predict

BINARY_SETTLEMENT = {
    "nba": "FULL_GAME_OT",
    "wnba": "FULL_GAME_OT",
    "cfb": "FULL_GAME_OT",
    "mlb": "COMPLETED_GAME_EXTRA_INNINGS",
    "nhl": "FULL_GAME_OT_SO_PLUS_ONE",
    "cbb": "FULL_GAME_INCLUDING_OVERTIME",
}

FITS = (
    Path(__file__).resolve().parents[2] / "data/research/distribution_replay_20261007"
)


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fitted_products(league, row, card, package, manifest):
    """Run the residual model on its own retained parent and feature semantics."""
    directory = FITS / league

    def retained(name):
        path = directory / name
        if file_hash(path) != manifest[f"{league}/{name}"]:
            raise ValueError("RETAINED_FIT_HASH_MISMATCH")
        return json.loads(path.read_bytes())

    parent = retained("parent.json")
    cutoff = card["as_of_utc"]
    if D.stamp(parent["created_at_utc"]) > D.stamp(cutoff):
        raise ValueError("PARENT_NOT_AVAILABLE_AT_CUTOFF")
    pkg, package_hash = package
    common.current(pkg, cutoff)
    if (
        row.get("model_state_config_hash") != pkg["model_sha256"]
        or row["model_id"] != pkg["model_id"]
    ):
        raise ValueError("CURRENT_PACKAGE_BINDING")
    event = next((e for e in pkg["events"] if e["event_id"] == row["event_id"]), None)
    if not event or any(
        event[k] != row[k] for k in ("home_team", "away_team", "start_time_utc")
    ):
        raise ValueError("EVENT_PACKAGE_BINDING")
    if league == "cfb":
        if event["week"] < 2 or event["division_scope"] != "FBS_VS_FBS":
            raise ValueError("CFB_PARENT_SCOPE")
        features = row["model_input_snapshot"]
        names = parent["source"]["features"]
    else:
        from models.current.baseline import FEATURES, feature

        features = feature(pkg["team_state"], event, parent["source"]["prior"])
        names = FEATURES
    values = [features[k] for k in names]
    binding = D.digest([event, package_hash, parent, features])
    products = {}
    for product in ("margin", "total"):
        if product not in parent["fitted"] and league != "mls":
            continue
        if league == "mls":
            home, away = [
                predict(parent["fitted"][k], values)
                for k in ("home_goals", "away_goals")
            ]
            center = home - away if product == "margin" else home + away
        else:
            center = predict(parent["fitted"][product], values)
        model = retained(product + "_empirical.json")
        if D.stamp(model["created_at_utc"]) > D.stamp(cutoff):
            raise ValueError("RESIDUAL_FIT_AFTER_CUTOFF")
        distribution = D.predict(
            model,
            mean=center,
            event_id=row["event_id"],
            cutoff=cutoff,
            parent_model_id=parent["model_id"],
            information_set=model["information_set"],
            parent_forecast_sha256=binding,
            scale_features=features,
        )
        products[product] = distribution
    return products


def score_contract(distribution, contract):
    """The input handicap belongs to the displayed selection. Internally use home orientation."""
    side = contract["side"]
    line = D.finite(contract["line"])
    if contract["settlement"] != distribution["settlement"]:
        raise ValueError("SETTLEMENT_MISMATCH")
    home_line = -line if side == "AWAY" else line
    if distribution["league"] != "cbb":
        return D.price(distribution, home_line, side)
    margin = distribution["product"] == "margin"
    if (
        side not in (("HOME", "AWAY") if margin else ("OVER", "UNDER"))
        or line * 2 != round(line * 2)
        or (not margin and line < 0)
    ):
        raise ValueError("INVALID_CBB_CONTRACT")
    result = dict.fromkeys(D.STATES, 0.0)
    for value, mass in zip(distribution["support"], distribution["masses"]):
        diff = value + home_line if margin else value - line
        if side in ("AWAY", "UNDER"):
            diff = -diff
        result["win" if diff > 0 else "loss" if diff < 0 else "push"] += mass
    return result


def cbb_products(row):
    if row.get("settlement") != "FULL_GAME_INCLUDING_OVERTIME":
        raise ValueError("UNSUPPORTED_CBB_SETTLEMENT")
    products = {}
    for product in ("margin", "total"):
        law = row["distributions"][product]
        support, masses = law["support"], law["masses"]
        if (
            not support
            or len(support) != len(masses)
            or any(type(n) is not int for n in support)
            or any(not math.isfinite(p) or p < 0 for p in masses)
            or not math.isclose(sum(masses), 1.0)
            or (product == "total" and min(support) < 0)
        ):
            raise ValueError("INVALID_CBB_DISTRIBUTION")
        products[product] = dict(
            **law,
            league="cbb",
            product=product,
            settlement=row["settlement"],
            model_id=row["model_id"],
            distribution_sha256=D.digest(law),
        )
    return products


def wnba_products(row, cutoff):
    parent = "wnba.rs.ff7_logit_ridge.v1_0.shadow"
    if row["model_id"] != parent or D.stamp(cutoff) < D.stamp("2026-08-30T00:00:00Z"):
        raise ValueError("WNBA_RESIDUAL_PARENT_OR_CUTOFF")
    hashes = {
        "margin": "ae9720d42ee28dc7e6cb22a3dd41e9d27d728371c1937cd552cf71a1c3e164e6",
        "total": "4cfa783c443161d6572bcd29b7f17689778831f7c75bcea80ba00db10ae60d10",
    }
    output = {}
    for product, sha in hashes.items():
        path = (
            FITS.parents[1] / "wnba/model" / f"wnba_{product}_residuals_2026-08-29.npy"
        )
        if file_hash(path) != sha:
            raise ValueError("WNBA_RESIDUAL_HASH")
        center = row["diagnostics"]["home_margin" if product == "margin" else "total"]
        # The retained walk-forward error is prediction minus actual.
        values = D.finite(center) - np.load(path, allow_pickle=False)
        lo = np.floor(values)
        support = np.r_[lo, lo + 1]
        masses = np.r_[1 - (values - lo), values - lo]
        keep = support != 0 if product == "margin" else support > 0
        output[product] = D.make_distribution(
            support[keep],
            masses[keep],
            league="wnba",
            product=product,
            settlement="FULL_GAME_OT",
            model_id=f"{parent}.{product}.walkforward_residual.v1",
            provenance=dict(
                parent_row_sha256=D.digest(row),
                error_bank_sha256=sha,
                event_id=row["event_id"],
                cutoff=cutoff,
            ),
        )
    return output


def reference_ladder(law):
    # Provide adjacent half-point thresholds even when no quoted market was captured.
    median = int(law["support"][np.searchsorted(np.cumsum(law["masses"]), 0.5)])
    margin = law["product"] == "margin"
    center = -median if margin else median
    lines = [
        center + offset
        for offset in (-1.5, -0.5, 0.5, 1.5)
        if margin or center + offset >= 0
    ]
    result = []
    for line in lines:
        contract = dict(
            side="HOME" if margin else "OVER", line=line, settlement=law["settlement"]
        )
        result.append(dict(**contract, probabilities=score_contract(law, contract)))
    return result


def scoreboard_context(league, captured, events):
    """Retained pre-start ESPN board. Provider update time and execution authority are unknown."""
    packet = {"league": league, "phase": "pregame", "events": {}}
    settlement = "FULL_GAME_OT_REGULAR" if league == "nfl" else BINARY_SETTLEMENT[league]
    for event in events:
        eid = event["event_id"]
        source = captured.get(eid.split(":")[-1])
        if not source:
            continue
        raw = source["event"]
        if raw.get("status", {}).get("type", {}).get("state") != "pre" or D.stamp(
            raw["date"]
        ) != D.stamp(event["start_time_utc"]):
            continue
        comp = raw["competitions"][0]
        teams = {t["homeAway"]: t for t in comp["competitors"]}
        if any(
            str(teams[side]["id"]) != str(event[side + "_id"])
            for side in ("home", "away")
        ):
            continue
        records = []
        for quote in comp.get("odds") or []:
            provider = (quote.get("provider") or {}).get("name")
            if not provider:
                continue
            for product, key, sides in (
                ("margin", "pointSpread", ("home", "away")),
                ("total", "total", ("over", "under")),
                ("moneyline", "moneyline", ("home", "away")),
            ):
                for side in sides:
                    close = ((quote.get(key) or {}).get(side) or {}).get("close") or {}
                    try:
                        if product == "moneyline":
                            line = None
                        else:
                            line = D.finite(float(str(close["line"]).lstrip("ouOU")))
                        price = int(close["odds"])
                        if abs(price) < 100:
                            continue
                    except (ValueError, KeyError, TypeError):
                        continue
                    records.append(
                        dict(
                            kind="contract",
                            product=product,
                            side=side.upper(),
                            line=line,
                            settlement=settlement,
                            provider=provider,
                            american_odds=price,
                            observed=None,
                            clock_basis="RETRIEVAL_ONLY",
                            retrieved=source["retrieved_at_utc"],
                            source_sha256=source["source_sha256"],
                            event_start=raw["date"],
                            home=event["home_team"],
                            away=event["away_team"],
                        )
                    )
        if records:
            packet["events"][eid] = records
    return packet


def build(card, *, context=None, phase="pregame", source_root=None):
    league = card["league"].lower()
    rows = []
    context = context or {}
    if context and (
        context.get("league", "").lower() != league
        or context.get("phase") != phase
        or (
            context.get("card_sha256") is not None
            and context["card_sha256"] != D.digest(card)
        )
    ):
        raise ValueError("CONTEXT_CARD_BINDING")
    package = manifest = None
    for row in sorted(
        card["forecasts"], key=lambda r: (D.stamp(r["start_time_utc"]), r["event_id"])
    ):
        eid = row["event_id"]
        item = dict(
            event_id=eid,
            start=row["start_time_utc"],
            home=row.get("home_team"),
            away=row.get("away_team"),
            model_id=row.get("model_id"),
            status=row.get("forecast_status"),
            products={},
            contracts=[],
            native_winner=row.get("model_winner"),
            native_probability=row.get("model_p"),
            simulation=row.get("simulation"),
            parent_row_sha256=D.digest(row),
        )
        flags = (card.get("market_input"), row.get("market_input"),
                 (row.get("diagnostics") or {}).get("market_input"))
        if any(type(value) is bool for value in flags):
            item["market_input"] = any(value is True for value in flags)
        if row.get("cohort") or card.get("cohort"):
            item["cohort"] = row.get("cohort") or card["cohort"]
        rows.append(item)
        if row.get("forecast_status") != "FORECAST_GENERATED":
            continue
        if league == "cbb" and row.get("p_home_win") is not None:
            hp = row["p_home_win"]
            item.update(
                native_winner=row["home_team"] if hp >= 0.5 else row["away_team"],
                native_probability=max(hp, 1 - hp),
            )
        if league == "mls":
            details = row.get("diagnostics", {})
            values = details.get("analytic_probabilities", [])
            if (
                details.get("outcome_order") == ["away", "draw", "home"]
                and len(values) == 3
                and all(type(v) in (int, float) and 0 <= v <= 1 for v in values)
                and math.isclose(sum(values), 1)
            ):
                item["winner_1x2"] = dict(zip(("AWAY", "DRAW", "HOME"), values))
        from scripts.card_admission import COMBINED, total_location_check, verify_nfl_total
        selected_total = None
        if league == "nfl" and phase == "pregame" and row.get("model_id") == COMBINED:
            if source_root is None:
                raise ValueError("NFL_TOTAL_BOUND_SOURCE_DIRECTORY_REQUIRED")
            selected_total = verify_nfl_total(row, {}, Path(source_root), cutoff=card["as_of_utc"],
                                              issued_utc=card["generated_at_utc"])
            item["total_location_check"] = total_location_check(
                row["diagnostics"]["arms"]["qb"]["prediction"]["total_points"], row["projected_total"])
            item["parent_issued_utc"] = card["generated_at_utc"]
        try:
            if phase != "pregame":
                raise ValueError("LIVE_REQUIRES_SEPARATE_CONDITIONAL_LAW")
            if D.stamp(card["generated_at_utc"]) >= D.stamp(row["start_time_utc"]):
                raise ValueError("PARENT_POST_START")
            if league == "cbb":
                item["products"] = cbb_products(row)
            elif selected_total is not None:
                item["products"] = {"total": selected_total}
            elif league == "nfl":
                from models.nfl.contextual import margin_distribution as nfl

                if row.get("model_id") != nfl.PARENT_ID:
                    raise ValueError("NO_BOUND_QB_MARGIN_FOR_THIS_ARM")
                bundle = row["diagnostics"]
                config = nfl.load_config(
                    FITS.parents[1] / "nfl/qb_margin_full_support_v1/runtime.json"
                )
                # The adapter verifies parent code, features, scoring head and timing.
                overlay, _ = nfl.build(bundle, config, n=100000, retrospective=False)
                item["products"] = {"margin": overlay["distribution"]}
                item["margin_simulation"] = overlay["margin_report"]["simulation"]
            elif league == "wnba":
                item["products"] = wnba_products(row, card["as_of_utc"])
            elif league in ("nba", "nhl") and row.get("model_id") == f"{league}.availability.final_margin.research.v1":
                from models.current.availability import verify
                item["products"] = {"margin": verify(row, {}, source_root, card["as_of_utc"])}
            elif league in ("nba", "nhl", "mls", "cfb"):
                if package is None:
                    package = common.load(league)
                    manifest = json.loads((FITS / "manifest.json").read_bytes())
                item["products"] = fitted_products(league, row, card, package, manifest)
            else:
                raise ValueError(
                    "EXTRA_INNINGS_SCORE_LAW_UNAVAILABLE"
                    if league == "mlb"
                    else "NO_AUTOMATIC_RESIDUAL_FIT_FOR_PARENT"
                )
        except (ValueError, KeyError, OSError, TypeError) as exc:
            item["distribution_unavailable"] = str(exc)
        item["hypothetical_alternates"] = {
            key: reference_ladder(law) for key, law in item["products"].items()
        }
        item["unavailable_products"] = [
            k for k in ("margin", "total") if k not in item["products"]
        ]
        scenario_quotes = []
        # All external inputs are joined after the numerical model finishes.
        for record in context.get("events", {}).get(eid, []):
            try:
                if (
                    D.stamp(record["event_start"]) != D.stamp(row["start_time_utc"])
                    or record["home"] != row["home_team"]
                    or record["away"] != row["away_team"]
                ):
                    raise ValueError("MATCHUP_IDENTITY")
                cutoff = D.stamp(card["as_of_utc"])
                if phase == "live":
                    cutoff = D.stamp(context["as_of_utc"])
                    if (
                        not D.stamp(row["start_time_utc"])
                        <= cutoff
                        <= datetime.now(timezone.utc)
                    ):
                        raise ValueError("LIVE_STATE_CUTOFF")
                retrieved = D.stamp(record["retrieved"])
                observed = record["observed"]
                if (
                    retrieved > cutoff
                    or (
                        observed is None
                        and record.get("clock_basis") != "RETRIEVAL_ONLY"
                    )
                    or (observed is not None and D.stamp(observed) > retrieved)
                ):
                    raise ValueError("INPUT_CLOCK_ORDER")
                D.source_hash(record["source_sha256"])
                if not record["provider"]:
                    raise ValueError("SOURCE_REQUIRED")
                if record["kind"] == "contract":
                    if phase == "live" and (
                        observed is None
                        or D.stamp(observed) < D.stamp(row["start_time_utc"])
                    ):
                        raise ValueError("LIVE_QUOTE_CLOCK")
                    scenario_quotes.append(record)
                    if phase == "live":
                        continue
                    if record["product"] == "moneyline":
                        if (
                            league == "mls"
                            and record["settlement"] == "REGULATION_90_STOPPAGE"
                            and record["line"] is None
                        ):
                            p = item["winner_1x2"][record["side"]]
                            item["contracts"].append(
                                dict(
                                    snapshot=record,
                                    probabilities=dict(win=p, push=0.0, loss=1 - p),
                                )
                            )
                            continue
                        if (
                            league not in BINARY_SETTLEMENT
                            or record["settlement"] != BINARY_SETTLEMENT[league]
                            or record["side"] not in ("HOME", "AWAY")
                            or record["line"] is not None
                        ):
                            raise ValueError("BINARY_WINNER_SETTLEMENT_REQUIRED")
                        winner = item["native_winner"]
                        if winner not in (row["home_team"], row["away_team"]):
                            raise ValueError("WINNER_UNAVAILABLE")
                        p = D.finite(item["native_probability"])
                        if not 0 <= p <= 1:
                            raise ValueError("INVALID_WIN_PROBABILITY")
                        if winner != row[record["side"].lower() + "_team"]:
                            p = 1 - p
                        item["contracts"].append(
                            dict(
                                snapshot=record,
                                probabilities=dict(win=p, push=0.0, loss=1 - p),
                            )
                        )
                        continue
                    probabilities = score_contract(
                        item["products"][record["product"]], record
                    )
                    contract = dict(snapshot=record, probabilities=probabilities)
                    if selected_total is not None and record["product"] == "total":
                        from scripts.card_admission import total_contract_receipt
                        contract["total_receipt"] = total_contract_receipt(
                            selected_total, record, probabilities, card["generated_at_utc"])
                    item["contracts"].append(contract)
                elif record["kind"] == "live_state_scenario":
                    if (
                        phase != "live"
                        or observed is None
                        or D.stamp(observed) < D.stamp(row["start_time_utc"])
                    ):
                        raise ValueError("IN_GAME_OBSERVATION_REQUIRED")
                    from pipelines.cards.live_forecast import forecast

                    scenario = forecast(league, eid, record, cutoff)
                    item.setdefault("scenarios", []).append(
                        dict(
                            provider=record["provider"],
                            source_sha256=record["source_sha256"],
                            result=scenario,
                        )
                    )
                elif record["kind"] == "cbb_pace_scoring_scenario":
                    start = D.stamp(row["start_time_utc"])
                    if (
                        league != "cbb"
                        or phase != "pregame"
                        or D.stamp(card["generated_at_utc"]) >= start
                    ):
                        raise ValueError("PREGAME_CBB_REQUIRED")
                    from pipelines.cards.cbb_pace_scoring import forecast

                    scenario = forecast(record, eid, cutoff, start)
                    item.setdefault("scenarios", []).append(
                        dict(
                            provider=record["provider"],
                            source_sha256=record["source_sha256"],
                            result=scenario,
                        )
                    )
                elif record["kind"] == "nba_possession_scenario":
                    if (
                        league != "nba"
                        or phase != "pregame"
                        or D.stamp(card["generated_at_utc"])
                        >= D.stamp(row["start_time_utc"])
                    ):
                        raise ValueError("PREGAME_NBA_REQUIRED")
                    from models.nba.efficiency_monte_carlo_shadow_v1_1 import run

                    snapshot = record["snapshot"]
                    if any(
                        snapshot[k] != v
                        for k, v in (
                            ("event_id", eid),
                            ("home_team", row["home_team"]),
                            ("away_team", row["away_team"]),
                        )
                    ):
                        raise ValueError("SCENARIO_MATCHUP_MISMATCH")
                    if (
                        D.digest(record["fit"]) != record["fit_sha256"]
                        or D.stamp(record["fit_available"]) > cutoff
                    ):
                        raise ValueError("SCENARIO_FIT_BINDING")
                    scenario = run(snapshot, record["fit"], 150000)
                    item.setdefault("scenarios", []).append(
                        dict(
                            provider=record["provider"],
                            source_sha256=record["source_sha256"],
                            fit_sha256=record["fit_sha256"],
                            result=scenario,
                        )
                    )
                elif record["kind"] in (
                    "external_forecast",
                    "matchup_statistics",
                    "research_projection",
                ):
                    item.setdefault("comparisons", []).append(record)
                else:
                    raise ValueError("UNKNOWN_RECORD_KIND")
            except (ValueError, KeyError, TypeError) as exc:
                item.setdefault("exclusions", []).append(
                    dict(record=record, reason=str(exc))
                )
        if (phase == "pregame" and league in ("nba", "nhl")
                and row.get("model_id") == f"{league}.availability.final_margin.research.v1"):
            from models.current.availability import product_receipts
            item["parent_issued_utc"] = card["generated_at_utc"]
            item["availability_receipts"] = product_receipts(row, item, item["parent_issued_utc"])
        for scenario in item.get("scenarios", []):
            for key, law in scenario["result"].get("products", {}).items():
                for q in scenario_quotes:
                    if (
                        q.get("product") == key
                        and q.get("settlement") == law["settlement"]
                    ):
                        try:
                            probabilities = score_contract(law, q)
                        except (ValueError, KeyError, TypeError) as exc:
                            scenario.setdefault("exclusions", []).append(
                                dict(record=q, reason=str(exc))
                            )
                            continue
                        scenario.setdefault("contracts", []).append(
                            dict(snapshot=q, probabilities=probabilities)
                        )
    finished = datetime.now(timezone.utc).isoformat()
    for item in rows:
        item["timing"] = (
            "LIVE"
            if phase == "live"
            else (
                "POST_START_REPLAY"
                if D.stamp(finished) >= D.stamp(item["start"])
                else "PRE_START"
            )
        )
    return dict(
        schema="sports.cross_league_forecast_review.v1",
        league=league,
        phase=phase,
        created_at_utc=finished,
        parent_input_cutoff_utc=card.get("as_of_utc"),
        parent_writer_utc=card.get("generated_at_utc"),
        slate=card.get("card_date"),
        parent_card_sha256=D.digest(card),
        rows=rows,
        unmatched_event_ids=sorted(
            set(context.get("events", {})) - {r["event_id"] for r in rows}
        ),
        research_only=True,
        prospective_grade_eligible=False,
        action_authority=False,
    )


def write_review(card, path, *, context_path=None, phase="pregame", source_root=None):
    context = json.loads(Path(context_path).read_bytes()) if context_path else None
    packets = []
    if context_path:
        packets.append(file_hash(Path(context_path)))
    # The scheduled board can consume separately frozen scouting and challenger inputs.
    day = card.get("card_date", card.get("slate_date"))
    league = card["league"].lower()
    if (
        day
        and phase == "pregame"
        and league in ("nba", "cbb", "mlb", "nfl", "nhl", "wnba", "mls", "cfb")
    ):
        from datetime import date

        day = date.fromisoformat(day).isoformat()
        supplemental_path = FITS.parent / "forecast_inputs" / day / (league + ".json")
        if supplemental_path.is_file() and file_hash(supplemental_path) not in packets:
            packet = json.loads(supplemental_path.read_bytes())
            for source in (packet, context or packet):
                if (
                    source["league"].lower() != league
                    or source["phase"] != phase
                    or source.get("card_sha256", D.digest(card)) != D.digest(card)
                ):
                    raise ValueError("CONTEXT_CARD_BINDING")
            if context is None:
                context = packet
            else:
                events = context.setdefault("events", {})
                for eid, extra in packet["events"].items():
                    events.setdefault(eid, []).extend(extra)
            packets.append(file_hash(supplemental_path))
    report = build(card, context=context, phase=phase, source_root=source_root or Path(path).parent)
    report["context_packet_sha256"] = packets
    with Path(path).open("x") as out:
        json.dump(report, out, allow_nan=False, separators=(",", ":"))
    return report

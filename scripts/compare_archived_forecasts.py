"""Join original archived forecasts to a supplied Pacific-date fixture census."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import daily_card_workflow as daily
from scripts.card_favorites import _soccer_vector


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def indexed(rows, field):
    result = {}
    for row in rows:
        key = row[field]
        require(isinstance(key, str) and key.strip() and key not in result, f"DUPLICATE_OR_MISSING_{field}:{key}")
        result[key] = row
    return result


def csv_index(path, field):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return indexed(csv.DictReader(handle), field)


def number(value):
    if value in (None, ""):
        return None
    result = float(value)
    require(not isinstance(value, bool) and math.isfinite(result), "NONFINITE_OR_BOOLEAN_NUMBER")
    return result


def probability(value):
    result = number(value)
    require(result is not None and 0 <= result <= 1, "INVALID_PROBABILITY")
    return result


def same_event(row, home_key, away_key, time_key, f):
    require((row[home_key], row[away_key]) == (f["home"], f["away"])
            and daily.instant(row[time_key]) == daily.instant(f["start_pacific"]), "FIXTURE_OR_SIDE_MISMATCH")


def pregame(cutoff, issued, start, earlier=None):
    deadline = min(daily.instant(start), daily.instant(earlier or start))
    require(daily.instant(cutoff) <= daily.instant(issued) < deadline, "ISSUE_OR_CUTOFF_NOT_PREGAME")


def output_values(home, away, draw, favorite, f, home_score, away_score, margin, margin_field):
    probabilities = {"home": probability(home), "away": probability(away)}
    labels = {"home": f["home"], "away": f["away"]}
    if draw not in (None, ""):
        probabilities["draw"] = probability(draw)
        labels["draw"] = "Draw"
    require(math.isclose(sum(probabilities.values()), 1, abs_tol=1e-9, rel_tol=0), "OUTCOME_MASS")
    leaders = [labels[key] for key, p in probabilities.items() if p == max(probabilities.values())]
    require(favorite in leaders, "MODEL_SIDE_PROBABILITY_CONFLICT")
    h, a = number(home_score), number(away_score)
    signed_margin = number(margin)
    center_margin = h - a if h is not None and a is not None else None
    def leader(value):
        if value is None:
            return None
        return f["home"] if value > 0 else f["away"] if value < 0 else "Draw"
    score_side = leader(center_margin if center_margin is not None else signed_margin)
    score_basis = "published_home_minus_away_score" if center_margin is not None else margin_field if signed_margin is not None else None
    return {"probabilities": probabilities, "model_favorite": favorite, "tied_probability_leaders": leaders if len(leaders) > 1 else [],
            "projected_home_score": h, "projected_away_score": a, "score_leader": score_side, "score_leader_basis": score_basis,
            "signed_home_margin": signed_margin, "home_margin_field": margin_field if signed_margin is not None else None,
            "score_center_margin_direction_conflict": leader(center_margin) != leader(signed_margin)
                if center_margin is not None and signed_margin is not None else None,
            "winner_score_disagreement": score_side != favorite if score_side is not None else None}


def local_read(row, f):
    if row is None:
        return {"status": "NO_LOCAL_ROW"}
    evidence = {k: row.get(k) or None for k in ("event", "model", "state_sha256", "vintage", "settlement",
                                                "reason", "cutoff", "created", "source_url", "model_state_config_hash",
                                                "input_snapshot_hash", "winner_target")}
    try:
        same_event(row, "home", "away", "start", f)
        require(row["league"].upper() == f["league"], "LEAGUE_MISMATCH")
        if row.get("model_home_p") in ("", None):
            return {**evidence, "status": "NO_LOCAL_WINNER_PROBABILITY"}
        pregame(row["cutoff"], row["created"], f["start_pacific"])
        require(row.get("model"), "MISSING_MODEL_ID")
        require(f["league"] != "MLS" or row.get("model_draw_p"), "MISSING_1X2_DRAW")
        values = output_values(row["model_home_p"], row["model_away_p"], row.get("model_draw_p"),
                               row["model_favorite"], f, row.get("home_points"), row.get("away_points"),
                               row.get("direct_home_margin"), "direct_home_margin")
        return {**evidence, **values, "status": "ISSUED_PREGAME"}
    except (ValueError, KeyError, TypeError) as exc:
        return {**evidence, "status": "SOURCE_CONFLICT", "conflict": str(exc)}


def hosted_archive(path, expected):
    sha = daily.digest(path)
    require(sha == expected.removeprefix("sha256:"), "HOSTED_ARCHIVE_DIGEST")
    with ZipFile(path) as z:
        names = [i.filename for i in z.infolist() if not i.is_dir()]
        manifest = json.loads(z.read("manifest.json"))
        require(len(names) == len(set(names)) and set(manifest) == set(names) - {"manifest.json"}, "HOSTED_MANIFEST_CENSUS")
        for name, pin in manifest.items():
            require(hashlib.sha256(z.read(name)).hexdigest() == pin, f"HOSTED_MEMBER_DIGEST:{name}")
        report = json.loads(z.read("report.json"))
        board = indexed(json.loads(z.read("board.json")), "event_id")
        require(report["schema"] == "sports.daily_card_aggregate.v1" and report["action_authority"] is False
                and report["board_rows"] == len(board), "AGGREGATE_IDENTITY")
        stages = {}
        identities = set()
        for league, stage in report["stage_results"].items():
            if not stage.get("card"):
                continue
            member = f"native/{league}/{Path(stage['card']).name}"
            require(stage["card_sha256"] == manifest[member] and stage["date"] == report["date"], "NATIVE_STAGE_BINDING")
            identity = (stage["run_id"], stage["run_attempt"], stage["code_sha"])
            require(all(re.fullmatch(r"[1-9][0-9]*", str(v)) for v in identity[:2])
                    and re.fullmatch("[a-f0-9]{40}", identity[2]), "RUN_IDENTITY")
            identities.add(identity)
            card = json.loads(z.read(member))
            require(card["league"].lower() == league and (card.get("card_date") or card.get("date")) == report["date"],
                    "NATIVE_CARD_IDENTITY")
            stages[league] = (stage, member, card, indexed(card["forecasts"], "event_id"))
        require(len(identities) <= 1, "MIXED_RUN_IDENTITIES")
        identity = next(iter(identities), (None, None, None))
    return report["date"], board, stages, {"sha256": sha, "run_id": identity[0], "run_attempt": identity[1],
                                           "code_sha": identity[2], "report_sha256": manifest["report.json"]}


def hosted_read(row, stages, f):
    stage = stages.get(f["league"].lower())
    event = f["event_id"]
    eligible = stage is not None and event in stage[0].get("verified_event_ids", [])
    evidence = {"event_id": event, "board_verified_pregame": row.get("verified_pregame") if row else None}
    if stage is not None:
        receipt, member, card, rows = stage
        evidence.update(member=member, native_card_sha256=receipt["card_sha256"], issued=card["generated_at_utc"],
                        cutoff=card.get("requested_as_of_utc") or card.get("as_of_utc"))
    try:
        if row is None:
            require(not eligible, "VERIFIED_NATIVE_WINNER_MISSING_BOARD_ROW")
            return {**evidence, "status": "NO_HOSTED_BOARD_ROW"}
        same_event(row, "home", "away", "start_utc", f)
        require(row["league"].upper() == f["league"] and row["verified_pregame"] is eligible, "STAGE_OR_BOARD_CONFLICT")
        if not eligible:
            return {**evidence, "status": "NO_VERIFIED_HOSTED_WINNER", "native_status": row.get("native_status")}
        n = rows[event]
        same_event(n, "home_team", "away_team", "start_time_utc", f)
        require(n["forecast_status"] == "FORECAST_GENERATED" and n["model_id"] == row["model_id"] and n["model_id"],
                "NATIVE_WINNER_IDENTITY")
        pregame(evidence["cutoff"], evidence["issued"], f["start_pacific"], n.get("pregame_cutoff_utc"))
        winner = row["winner"]
        if f["league"] == "MLS":
            vector = _soccer_vector(n, "analytic_probabilities")
            require(vector is not None and winner == n["model_winner"], "NATIVE_1X2_MISSING_OR_MISMATCHED")
            a, draw, h = vector
        else:
            draw = None
            if f["league"] == "CBB":
                h = probability(n["p_home_win"])
            else:
                require(n["model_winner"] == winner and winner in (f["home"], f["away"]), "NATIVE_WINNER_SIDE")
                p = probability(n["model_p"])
                h = p if winner == f["home"] else 1 - p
                for external in ((n.get("grading") or {}).get("analytic_p_home"), (n.get("diagnostics") or {}).get("home_win")):
                    if external is not None:
                        require(math.isclose(h, probability(external), rel_tol=0, abs_tol=1e-12), "NATIVE_HOME_SIDE_CONFLICT")
            a = 1 - h
        if f["league"] == "CBB":
            margin, margin_field = n.get("home_margin"), "home_margin"
        else:
            margin, margin_field = (n.get("diagnostics") or {}).get("home_margin"), "diagnostics.home_margin"
        values = output_values(h, a, draw, winner, f, n.get("projected_home_score", n.get("projected_home_points")),
                               n.get("projected_away_score", n.get("projected_away_points")), margin, margin_field)
        require(math.isclose(max(values["probabilities"].values()), probability(row["winner_probability"]),
                             rel_tol=0, abs_tol=1e-12), "DISPLAYED_WINNER_PROBABILITY")
        return {**evidence, **values, "status": "ISSUED_PREGAME", "model": n["model_id"],
                "input_snapshot_hash": n.get("input_snapshot_hash"), "model_state_config_hash": n.get("model_state_config_hash"),
                "winner_target": n.get("winner_target")}
    except (ValueError, KeyError, TypeError) as exc:
        return {**evidence, "status": "SOURCE_CONFLICT", "conflict": str(exc)}


def winner_parity(local, hosted):
    if local["status"] != "ISSUED_PREGAME" or hosted["status"] != "ISSUED_PREGAME":
        return "UNAVAILABLE"
    keys = ("model", "model_state_config_hash", "input_snapshot_hash", "winner_target")
    if any(not item.get(k) for item in (local, hosted) for k in keys):
        return "LINEAGE_INCOMPLETE"
    for k in ("model_state_config_hash", "input_snapshot_hash"):
        if any(not re.fullmatch(r"[0-9a-f]{64}", item[k]) for item in (local, hosted)):
            return "LINEAGE_INCOMPLETE"
    if (any(local[k] != hosted[k] for k in keys)
            or daily.instant(local["cutoff"]) != daily.instant(hosted["cutoff"])):
        return "DIFFERENT_MODEL_INPUT_TARGET_OR_CUTOFF"
    lp, hp = local["probabilities"], hosted["probabilities"]
    if lp.keys() != hp.keys() or any(not math.isclose(p, hp[k], rel_tol=0, abs_tol=1e-12) for k, p in lp.items()):
        return "MATCHED_LINEAGE_PROBABILITY_CONFLICT"
    return "MATCHED_LINEAGE_AGREEMENT"


def archived_contracts(local, board, fixture):
    """Report the actually displayed direction on each archived line. Quote changes matter."""
    if not local or not board:
        return []
    contracts = json.loads(board.get("exact_contracts") or "[]")
    grouped = {}
    for contract in contracts:
        q, saved = contract["snapshot"], contract.get("probabilities", {})
        product = q["product"]
        if product not in ("margin", "total") or not saved:
            continue
        same_event(q, "home", "away", "event_start", fixture)
        side, line = q["side"], number(q["line"])
        oriented_line = -line if product == "margin" and side == "AWAY" else line
        key = (product, q["provider"], q["source_sha256"], q.get("observed"), q["retrieved"],
               q["settlement"], oriented_line)
        group = grouped.setdefault(key, {})
        require(side not in group, "DUPLICATE_ARCHIVED_CONTRACT")
        group[side] = probability(saved["win"])
    checks = []
    for (product, provider, source, observed, retrieved, settlement, quote_line), sides in grouped.items():
        headline = local.get("spread_direction" if product == "margin" else "total_direction", "")
        name, _, raw_line = (headline or "").rpartition(" ")
        labels = {fixture["home"]: "HOME", fixture["away"]: "AWAY"} if product == "margin" else {"Over":"OVER", "Under":"UNDER"}
        entry = dict(product=product, local_direction=headline, hosted_line_home_or_total=quote_line,
                     provider=provider, source_sha256=source, observed=observed, retrieved=retrieved,
                     settlement=settlement, status="UNAVAILABLE")
        checks.append(entry)
        if name not in labels or set(sides) != set(labels.values()):
            continue
        local_line, local_side = number(raw_line), labels[name]
        if local_side == "AWAY":
            local_line = -local_line
        leaders = [side for side in sides if sides[side] == max(sides.values())]
        if len(leaders) > 1:
            entry["status"] = "HOSTED_TIED"
            continue
        diff_side, diff_line = local_side != leaders[0], local_line != quote_line
        entry.update(hosted_side=leaders[0], local_side=local_side, local_line_home_or_total=local_line,
                     status={(True, True): "SIDE_AND_THRESHOLD_SPLIT", (True, False): "SIDE_SPLIT",
                             (False, True): "THRESHOLD_SPLIT", (False, False): "SAME_SIDE_AND_THRESHOLD"}[(diff_side, diff_line)])
    return checks


def compare(census, local, archive, hosted_digest):
    fixtures = csv_index(census, "event_id")
    local_rows = csv_index(local, "event")
    day, board, stages, hosted = hosted_archive(archive, hosted_digest)
    extras = sorted((set(local_rows) | set(board)) - set(fixtures))
    rows, counts = [], Counter()
    for event, f in fixtures.items():
        require(f["home"] and f["away"] and f["home"] != f["away"], "CENSUS_SIDE_IDENTITY")
        require(daily.instant(f["start_pacific"]).astimezone(daily.PACIFIC).date().isoformat() == day, "CENSUS_SLATE_DATE")
        league = f.get("league") or event.partition(":")[0]
        f = {**f, "league": league.upper()}
        l, h = local_read(local_rows.get(event), f), hosted_read(board.get(event), stages, f)
        disposition = f.get("fixture_disposition") or f.get("dated_disposition") or None
        outside = disposition == "OUTSIDE_D1_SCOPE" or f.get("scope") == "OUTSIDE_SCOPE"
        lp, hp = (s["status"] == "ISSUED_PREGAME" for s in (l, h))
        parity = winner_parity(l, h)
        conflict = parity == "MATCHED_LINEAGE_PROBABILITY_CONFLICT" or "SOURCE_CONFLICT" in (l["status"], h["status"]) or (outside and (lp or hp))
        coverage = ("SOURCE_CONFLICT" if conflict else "OUTSIDE_SCOPE" if outside else "BOTH" if lp and hp
                    else "LOCAL_ONLY" if lp else "HOSTED_ONLY" if hp else "NEITHER")
        counts[coverage] += 1
        paired = lp and hp and not conflict
        rows.append({"event_id": event, "league": f["league"], "home": f["home"], "away": f["away"],
                     "start": f["start_pacific"], "census_disposition": disposition, "coverage": coverage, "local": l, "hosted": h,
                     "winner_probability_parity": parity,
                     "contract_comparisons": archived_contracts(local_rows.get(event), board.get(event), f) if paired else [],
                     "winner_disagreement": l["model_favorite"] != h["model_favorite"] if paired else None,
                     "home_probability_delta_hosted_minus_local": h["probabilities"]["home"] - l["probabilities"]["home"] if paired else None})
    return {"schema": "sports.archived_forecast_comparison.v1", "date": day, "fixtures": len(rows),
            "research_only": True, "publication_allowed": False, "action_authority": False, "official_units": 0,
            "predictive_validation": "NOT_ASSESSED", "census_sha256": daily.digest(census),
            "local_games_sha256": daily.digest(local), "hosted_archive": hosted, "coverage": dict(counts),
            "source_ids_outside_census": extras, "events": rows}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--census", type=Path, required=True, help="CSV: event_id, league, home, away, start_pacific; optional fixture_disposition or scope")
    p.add_argument("--local-games", type=Path, required=True, help="Original board/games.csv using its explicit model_home_p and model_away_p columns")
    p.add_argument("--hosted-archive", type=Path, required=True, help="Original GitHub daily-card aggregate ZIP")
    p.add_argument("--hosted-sha256", required=True, help="Expected archive SHA-256 from GitHub Actions")
    p.add_argument("--output", type=Path, help="New comparison JSON; default stdout")
    args = p.parse_args()
    result = compare(args.census, args.local_games, args.hosted_archive, args.hosted_sha256)
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(payload)
    else:
        sys.stdout.write(payload)


if __name__ == "__main__":
    main()

"""A common, home-oriented table for decisive binary full-game winner evaluation.

The primary observation is one event/model, not one side, book or export. Keep
every source row, including unsupported markets, pushes and unverified replays.
No assumption of portfolio, wager, prospective registration or fixture census.

A reviewed rolling export can attach an envelope
cross_sport_evidence={schema: "sports.cross_sport_evidence.v1", files: {path: raw_sha256}}.
Each candidate row's evidence object names native_card, final_receipt and
final_source paths beneath the export directory. The final receipt follows the
settle_forecast_review result schema. Admission requires independent review of
the whole export (including official-final provenance, normalization, model
identity and writer evidence), plus separate H2 enrollment for both raw prices.
Do not enroll files from caller-supplied hashes or self-declared status flags.
"""
from collections import defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

from models.common import discrete_research as D
from pipelines.cards.forecast_review import BINARY_SETTLEMENT
from pipelines.cards.rolling_rows import digest_quote, paired_price, quote_labels_compatible
from scripts.card_cutoff_evidence import RECEIPT_PATH, admitted_snapshots
from scripts.card_market_directions import _validate_snapshot
from scripts.settle_forecast_review import valid as valid_final


REVIEWED_EXPORTS = frozenset()  # No independently verified export enrolled at introduction.
PACIFIC = ZoneInfo("America/Los_Angeles")
_OFFICIAL = {"OFFICIAL", "official", "FINAL_OFFICIAL"}


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _read(root, files, name):
    path = (root / name).resolve()
    _require(not Path(name).is_absolute() and path.is_relative_to(root), "EVIDENCE_PATH_OUTSIDE_EXPORT")
    raw = path.read_bytes()
    _require(sha256(raw).hexdigest() == files.get(name), "EVIDENCE_BYTES_MISMATCH")
    return raw


def _prob(value):
    value = D.finite(value)
    _require(0 <= value <= 1, "INVALID_PROBABILITY")
    return value


def _validated(r, root, evidence, book):
    league = r["league"].lower()
    event, model = D.identity(r["event"], "EVENT"), D.identity(r["model"], "MODEL")
    _require(r["phase"] == "pregame" and r["contract_scenario"] is False, "NOT_NATIVE_PREGAME")
    _require(r.get("market_input") is False, "MARKET_BLIND_NOT_VERIFIED")
    _require(not r.get("schedule_hold") and r.get("status") != "SCHEDULE_HOLD", "SCHEDULE_HOLD")
    settlement = r["settlement"]
    scopes = D.SETTLEMENTS["nfl"] if league == "nfl" else [BINARY_SETTLEMENT[league]]
    _require(settlement in scopes and r["line"] is None, "UNSUPPORTED_SETTLEMENT")
    side = r["side"].upper()
    _require(side in ("HOME", "AWAY"), "UNSUPPORTED_SIDE")
    start, cutoff, writer, review = map(D.stamp, (
        r["start"], r["native_cutoff"], r["native_writer"], r["contract_review_writer"]))
    _require(cutoff <= writer <= review < start, "PREGAME_CLOCK_ORDER")
    _require(r["slate"] == start.astimezone(PACIFIC).date().isoformat(), "PACIFIC_SLATE_MISMATCH")
    home, away = D.identity(r["home"], "HOME"), D.identity(r["away"], "AWAY")
    _require(home != away, "AMBIGUOUS_ORIENTATION")

    _require(evidence.get("schema") == "sports.cross_sport_evidence.v1", "EVIDENCE_ENVELOPE_REQUIRED")
    files, refs = evidence["files"], r["evidence"]
    card = json.loads(_read(root, files, refs["native_card"]))
    _require(card["league"].lower() == league and D.digest(card) == r["forecast_sha256"]
             and card["card_date"] == r["slate"] and D.stamp(card["as_of_utc"]) == cutoff
             and D.stamp(card["generated_at_utc"]) == writer, "NATIVE_CARD_BINDING")
    parents = [f for f in card["forecasts"] if f["event_id"] == event and f["model_id"] == model]
    _require(len(parents) == 1, "NATIVE_PARENT_NOT_UNIQUE")
    f = parents[0]
    _require(f["forecast_status"] == "FORECAST_GENERATED" and (f["home_team"], f["away_team"]) == (home, away)
             and D.stamp(f["start_time_utc"]) == start, "NATIVE_FIXTURE_BINDING")
    flags = [card.get("market_input"), f.get("market_input"), (f.get("diagnostics") or {}).get("market_input")]
    _require(any(flag is False for flag in flags) and all(flag is None or flag is False for flag in flags),
             "NATIVE_MARKET_BLIND_NOT_VERIFIED")
    _require(not f.get("schedule_hold") and f.get("status") != "SCHEDULE_HOLD", "NATIVE_SCHEDULE_HOLD")
    if settlement == "FULL_GAME_OT_REGULAR":
        _require(f.get("winner_probability_basis") == "CONDITIONAL_DECISIVE", "NFL_TIE_BASIS_UNVERIFIED")
    if league == "cbb" and f.get("p_home_win") is not None:
        p = _prob(f["p_home_win"])
    else:
        _require(f["model_winner"] in (home, away), "NATIVE_WINNER_SIDE_REQUIRED")
        p = _prob(f["model_p"])
        p = p if f["model_winner"] == home else 1 - p
    _require(math.isclose(_prob(r["p"]), p if side == "HOME" else 1-p, rel_tol=0, abs_tol=1e-12),
             "NATIVE_PROBABILITY_MISMATCH")

    orig = r["original_quote"]
    _require(orig["side"] == side and orig["product"] == "moneyline" and orig["settlement"] == settlement,
             "ORIGINAL_CONTRACT_MISMATCH")
    _require(book is None or orig["provider"] == book, "OUTSIDE_DECLARED_BOOK")
    pair = {}
    for q in r["quote_group"]:
        _validate_snapshot(q, f, league)
        _require(q["product"] == "moneyline" and q["settlement"] == settlement
                 and digest_quote(q)[:-1] == digest_quote(orig)[:-1]
                 and q.get("tie_policy") == orig.get("tie_policy"), "MISMATCHED_PRICE_PAIR")
        _require(quote_labels_compatible(q, "SAME_CUTOFF")
                 and q.get("clock_basis") != "RETRIEVAL_ONLY" and q.get("observed")
                 and D.stamp(q["observed"]) == cutoff == D.stamp(q["retrieved"]), "NOT_SAME_CUTOFF_PRICE")
        if settlement == "FULL_GAME_OT_REGULAR":
            _require(q.get("tie_policy") == "REFUND", "NFL_TIE_CONTRACT_UNVERIFIED")
        _require(q["side"] not in pair or pair[q["side"]] == q, "CONFLICTING_PRICE_PAIR")
        pair[q["side"]] = q
    _require(set(pair) == {"HOME","AWAY"} and orig == pair[side], "BOTH_ORIGINAL_SIDES_REQUIRED")
    contracts = [{"snapshot":q} for q in pair.values()]
    parent_sha = D.digest(f)
    verified = admitted_snapshots(root, files, event, parent_sha, r["native_cutoff"], contracts)
    _require({D.digest(q) for q in pair.values()} == verified, "EXACT_QUOTE_ATTESTATIONS_REQUIRED")
    market = paired_price(pair["HOME"], {digest_quote(q):q for q in pair.values()})["p"]
    _require(market is not None, "TWO_VALID_AMERICAN_PRICES_REQUIRED")

    final = json.loads(_read(root, files, refs["final_receipt"]))
    raw_sha = sha256(_read(root, files, refs["final_source"])).hexdigest()
    _require(final["event_id"] == event and final["settlement"] == settlement
             and raw_sha == final["source_sha256"] == r["result_sha256"]
             and final["final_status"] == r["final_status"] and r["final_status"] in _OFFICIAL
             and D.stamp(r["result_observed"]) == D.stamp(final["observed"])
             and valid_final(final, r), "OFFICIAL_FINAL_BINDING")
    margin = final["home_score"] - final["away_score"]
    _require(margin or settlement == "FULL_GAME_OT_REGULAR", "TIED_FINAL_IN_NON_TIE_SETTLEMENT")
    outcome = int(margin > 0) if margin else None
    grade = "P" if not margin else "W" if (margin > 0) == (side == "HOME") else "L"
    _require(r["grade"] == grade, "FINAL_GRADE_MISMATCH")
    return dict(sport=league.upper(), model=model, event_id=event, home=home, away=away,
                slate=r["slate"], start=start.isoformat(), cutoff=cutoff.isoformat(), writer=writer.isoformat(),
                book=orig["provider"], settlement=settlement, parent_row_sha256=parent_sha,
                native_card_sha256=r["forecast_sha256"], native_card_file_sha256=files[refs["native_card"]],
                result_source_sha256=raw_sha, final_receipt_file_sha256=files[refs["final_receipt"]],
                final_observed=final["observed"], home_score=final["home_score"], away_score=final["away_score"],
                cutoff_attestation_sha256=files[RECEIPT_PATH], quote_observed=orig["observed"],
                quote_retrieved=orig["retrieved"], quote_source_sha256=orig["source_sha256"],
                quote_hashes=[D.digest(pair[s]) for s in ("HOME","AWAY")], result_status=r["final_status"],
                home_american_odds=pair["HOME"]["american_odds"], away_american_odds=pair["AWAY"]["american_odds"],
                p_model=p, p_market=market, outcome=outcome, delta_brier=None if outcome is None else
                (p-outcome)**2-(market-outcome)**2)


def build_table(paths, *, book=None):
    """Normalize retained rolling row exports; malformed whole files raise, bad rows remain visible."""
    table = []
    groups = defaultdict(list)
    for path in sorted(map(Path, paths), key=str):
        data = path.read_bytes()
        sha = sha256(data).hexdigest()
        archive = json.loads(data)
        records = archive["rows"] if isinstance(archive, dict) else archive
        if not isinstance(records, list):
            raise ValueError("ROLLING_ROWS_LIST_REQUIRED")
        for index, r in enumerate(records):
            raw = r if isinstance(r, dict) else {}
            row = dict(status="EXCLUDED", reasons=[], source=str(path), source_sha256=sha,
                       source_index=index, sport=str(raw.get("league") or "").upper(), model=raw.get("model"),
                       event_id=raw.get("event"), market=raw.get("market"), side=raw.get("side"),
                       source_grade=raw.get("grade"), slate=raw.get("slate"), p_model=None,
                       p_market=None, outcome=None, delta_brier=None)
            table.append(row)
            reasons = row["reasons"]
            if not isinstance(r, dict):
                reasons.append("MALFORMED_ROW")
                continue
            if r.get("market") != "moneyline":
                reasons.append("OUTSIDE_BINARY_WINNER_PRODUCT")
            if str(r.get("league","")).lower() not in {*BINARY_SETTLEMENT,"nfl"}:
                reasons.append("NO_COMPATIBLE_BINARY_SETTLEMENT")
            if sha not in REVIEWED_EXPORTS:
                reasons.append("EXPORT_NOT_INDEPENDENTLY_REVIEWED")
            if not r.get("original_quote") or not r.get("quote_group"):
                reasons.append("NO_RETAINED_PRICE_PAIR")
            if not r.get("evidence"):
                reasons.append("NO_NATIVE_AND_FINAL_EVIDENCE_BINDINGS")
            if reasons:
                continue
            try:
                values = _validated(r, path.parent.resolve(), archive.get("cross_sport_evidence",{}), book)
            except (KeyError, ValueError, TypeError, OSError, AttributeError, OverflowError) as err:
                reasons.append(str(err) if not isinstance(err, KeyError) else "MISSING_FIELD:"+str(err))
                continue
            row.update(values)
            groups[row["sport"],row["event_id"]].append(row)

    for rows in groups.values():
        # A shared fixture cannot have incompatible sides, starts, scores or
        # price references across models. Conflicts are never resolved by grade.
        common = {(r["home"],r["away"],r["start"],r["outcome"],r["settlement"],r["cutoff"],
                   r["book"],r["home_score"],r["away_score"],tuple(r["quote_hashes"])) for r in rows}
        if len(common) != 1:
            for row in rows:
                row["reasons"].append("AMBIGUOUS_FIXTURE_OR_COMPARISON_VINTAGE")
            continue
        models = defaultdict(list)
        for row in rows:
            models[row["model"]].append(row)
        for candidates in models.values():
            if len({(r["native_card_sha256"],r["parent_row_sha256"],r["p_model"])
                    for r in candidates}) > 1:
                for row in candidates:
                    row["reasons"].append("AMBIGUOUS_MODEL_VINTAGE")
                continue
            # For distinct source files the surviving observation must not
            # depend on directory layout or the order of CLI arguments.
            first, *duplicates = sorted(candidates, key=lambda r:(r["source_sha256"],r["source_index"],r["source"]))
            if first["outcome"] is None:
                first["reasons"].append("PUSH_OR_TIED_FINAL_EXCLUDED_FROM_BINARY_LOSSES")
            else:
                first["status"] = "ADMITTED"
            for row in duplicates:
                row.update(status="DUPLICATE", reasons=["DUPLICATE_EVENT_MODEL_OBSERVATION"])
    return table

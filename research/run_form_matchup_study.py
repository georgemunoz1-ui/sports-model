"""Hosted all-league study, with a separate paired population for every model and product."""
import argparse
from collections import Counter
from hashlib import sha256
import gzip
import importlib
import json
from pathlib import Path
import subprocess

from research.form_matchup_study import HEADS, as_of_profiles, evaluate
from research.form_matchup_reporting import summarize

ROOT = Path(__file__).resolve().parents[1]
LEAGUES = ("nfl", "cfb", "cbb", "nba", "wnba", "nhl", "mlb", "mls")
METRIC = {"p": "brier", "margin": "margin_mae", "total": "total_mae"}


def write_json(path, item):
    path.write_text(json.dumps(item, indent=2, sort_keys=True, allow_nan=False) + "\n")


def write_records(path, rows):
    with gzip.open(path, "wt") as f:
        for row in rows:
            print(json.dumps(row, sort_keys=True, separators=(",",":"), allow_nan=False),file=f)


def _inventory(league):
    reg = json.loads((ROOT/"data/model_selection/defaults_v1.json").read_bytes())["profiles"]
    ids = {v["default_model_id"] for k,v in reg.items() if k.startswith(league+":") and v.get("default_model_id")}
    path = ROOT/"data/research/form_matchup/source_arm_inventory.json"
    declared = [s for s in json.loads(path.read_bytes())["arms"] if s["league"].lower() == league]
    return sorted(ids), declared


def _select_control(games, model, primary):
    if model == primary:
        return games
    out = []
    for g in games:
        values = g.get("models", {}).get(model, {})
        out.append({**g, **{"base_"+key:values.get(key) for key in (*HEADS,"draw_p")}})
    return out


def _model_dir(mid):
    clean = "".join(c if c.isalnum() or c in "._-" else "_" for c in mid)
    return clean[:72] + "-" + sha256(mid.encode()).hexdigest()[:10]


def _study(adapter, league, root, revision):
    games = adapter.load()
    proofs = getattr(adapter,"RECONSTRUCTION_EVIDENCE",None)
    if proofs is not None:
        evidence_path = root/"reconstruction-evidence.json"
        evidence_path.parent.mkdir(parents=True,exist_ok=True)
        write_json(evidence_path,proofs)
    mids = {adapter.BASELINE_ID, *getattr(adapter, "ALTERNATE_IDS", ())}
    mids.update(mid for g in games for mid in g.get("models", {}))
    # Profiles consume an explicit non-market projection of each schedule row.
    history_keys = ("date", "season", "home", "away", "home_rate", "away_rate", "event_id",
                    "start_utc", "history_before_utc")
    history = [{k:g[k] for k in history_keys if k in g} for g in games]
    profiles = {g["event_id"]: prof for g, prof in as_of_profiles(history)}
    exclusions = getattr(adapter, "UNAVAILABLE_MODELS", {})
    settlement = getattr(adapter, "SETTLEMENT_HELD", {})
    out = []
    for season in adapter.EVAL_SEASONS:
        folder = root / season
        folder.mkdir(parents=True,exist_ok=True)
        window = getattr(adapter, "EVAL_WINDOWS", {}).get(season)
        targets = [g for g in games if (window[0] <= g["date"] <= window[1] if window else g["season"] == season)]
        if not targets:
            raise ValueError(f"no source population for {season}")
        # Save shared evidence once per adapter/fold. Per-head files carry exact event IDs.
        with_profile = [g for g in targets if profiles[g["event_id"]] is not None]
        write_records(folder/"team-profiles.jsonl.gz", (
            {"event_id":g["event_id"], "date":g["date"],"home":g["home"],"away":g["away"],
             "home_profile":profiles[g["event_id"]][0],"away_profile":profiles[g["event_id"]][1]}
            for g in with_profile))
        for mid in sorted(mids):
            dest = folder / _model_dir(mid)
            dest.mkdir()
            model_games = _select_control(games, mid, adapter.BASELINE_ID)
            for head in HEADS:
                path = dest / head
                path.mkdir()
                scored, held, info = evaluate(model_games, season, heads=(head,),window=window,
                                               three_way=league=="mls", profiles_by_id=profiles)
                for row in scored:
                    row.pop("profiles")
                    row["archived_home_spread"] = row.get("recorded_home_spread",row.get("home_spread"))
                    row["archived_total_line"] = row.get("total_line")
                    if "ats" in settlement:
                        row["home_spread"] = None
                    if "total" in settlement:
                        row["total_line"] = None
                    if league == "cfb" and row.get("home_spread") is not None and float(row["home_spread"]).is_integer():
                        row["home_spread"] = None
                    if league == "mls" and row.get("home_spread") is not None and (2*row["home_spread"]) % 1:
                        row["home_spread"] = None
                summary = summarize(scored,league,heads=(head,),three_way=league=="mls")
                # Some archives also provide publisher closes for the same fixed predictions.
                # Keep that population distinct from the decision-time board.
                if head=="p" and any(r.get("closing_prices") for r in scored):
                    closing_rows = [{**r, "home_ml":None, "away_ml":None, "draw_ml":None,
                                     "home_ml_decimal":None, "away_ml_decimal":None, "draw_ml_decimal":None,
                                     **(r.get("closing_prices") or {})} for r in scored]
                    close_summary = summarize(closing_rows, league, heads=(head,), three_way=league=="mls")
                    summary["separate_published_closing_prices"] = close_summary["moneyline_price_bands"]
                metric = METRIC[head]
                core = {k:info[k] for k in ("status","reason","training_events","evaluation_events",
                                             "paired_events","evaluation_held")}
                reasons = dict(Counter(s for r in held if r["phase"]=="evaluation" for s in r["reasons"]))
                record = dict(**core, league=league, model=mid, season=season, head=head,
                              metric=metric, baseline=summary["arms"]["baseline"][metric],
                              combined=summary["arms"]["combined"][metric], delta=summary["paired_change_vs_baseline"][metric],
                              arms={k:v[metric] for k,v in summary["arms"].items()}, reasons=reasons,
                              price_pairs=summary["moneyline_price_bands"]["available"] if head=="p" else
                                  summary["line_price_pairs"]["ats" if head=="margin" else "total"],
                              additional_closing_pairs=summary.get("separate_published_closing_prices",{}).get("available"),
                              exact_lines=None if head=="p" else sum(v["events"] for v in summary["line_bands"]["ats" if head=="margin" else "total"].values()),
                              settlement_held=settlement.get("ats" if head=="margin" else head),
                              winner_scoring_events=summary["winner_scoring_events"] if head=="p" else None,
                              correct_winners={k:v["ml_correct"] for k,v in summary["arms"].items()} if head=="p" else None,
                              win_loss_push={k:v["ats" if head=="margin" else "total"] for k,v in summary["arms"].items()}
                                if head!="p" else None)
                info.update(league=league, model_id=mid, season=season, code_sha=revision, inputs=adapter.SOURCES,
                            rate_definition=adapter.RATE_DESCRIPTION,price_definition=adapter.PRICE_DESCRIPTION,
                            research_id="form_matchup_product_residual.v2",original_historical_asof_verified=False,
                            market_as_predictor=False, official_units=0, action_authority=False)
                write_json(path/"fit-and-coverage.json", info)
                write_json(path/"summary.json", summary)
                write_records(path/"exclusions.jsonl.gz", held)
                write_records(path/"event-comparisons.jsonl.gz", scored)
                out.append(record)
    return out, exclusions


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--league", choices=LEAGUES, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args=parser.parse_args()
    league=args.league
    root=args.output/league
    root.mkdir(parents=True,exist_ok=False)
    revision=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip()
    runs, unavailable = [], {}
    modules = [league] + {"nba":["nba_native"], "nfl":["nfl_fusion","nfl_margin"], "nhl":["nhl_cdf"]}.get(league, [])
    for module in modules:
        adapter=importlib.import_module("research.form_matchup_"+module)
        outputs, holds=_study(adapter,league,root/module,revision)
        runs.extend(outputs)
        unavailable.update(holds)
    defaults, declared = _inventory(league)
    identities = {r["model"] for r in runs}
    evaluated_ids = {r["model"] for r in runs if r["status"] == "EVALUATED"}
    # Resolve source-inventory shorthand only where the archived native identity is known.
    aliases = {"cfb_efficiency:efficiency":"cfb.fbs.matchup_efficiency.v1.research",
               "wnba.rs.ff7_logit_ridge.v1_0.shadow:winner_margin":"wnba.rs.ff7_logit_ridge.v1_0.shadow",
               "wnba.rs.ff7_logit_ridge.v1_0.shadow:total":"wnba.rs.ff7_logit_ridge.v1_0.shadow",
               "nba_efficiency:efficiency":"nba.possession_efficiency.research.v2",
               "nba_efficiency:joint":"nba.possession_efficiency.joint.research.v2"}
    all_ids = set(defaults) | {a["arm_id"] for a in declared}
    missing = {mid:unavailable.get(mid,"No aligned market-blind, event-level control for this exact scope in the study inputs.")
               for mid in sorted(all_ids | set(unavailable) | identities) if aliases.get(mid,mid) not in evaluated_ids}
    inventory = dict(league=league, code_sha=revision, registered_defaults=defaults,
                     source_declared_scopes=declared, source_aliases={k:v for k,v in aliases.items() if v in identities},
                     paired_or_attempted_model_ids=sorted(identities),evaluated_model_ids=sorted(evaluated_ids),unavailable_models=missing,
                     evaluations=runs, live_card_active=False, official_units=0)
    write_json(root/"model-coverage.json", inventory)
    write_json(root/"hashes.json",{str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest()
                                   for p in sorted(root.rglob("*")) if p.is_file()})
    for row in runs:
        print("PRODUCT",row["model"],row["season"],row["head"],row["paired_events"],row["baseline"],row["combined"])


if __name__=="__main__":
    main()

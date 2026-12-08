"""Historical MLB V13 and P4 controls against official regular-season finals.

The trimmed MLB Stats API schedule is a derivative of the URL and hash below.
Fields retained: native gamePk, team IDs/names, original date, actual scheduled
start/resumption, status, final score. The final copy of a suspended game enters
subsequent history on the day play resumed. No price is borrowed across a
doubleheader; ambiguous or post-start quotes are excluded.
"""
from contextlib import chdir
import csv
from collections import Counter
from datetime import datetime, time, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SCHEDULE = "data/research/form_matchup/mlb_regular_season_2026.csv"
REPLAY = "data/mlb/evaluations/v13_full_30k.jsonl"
P4_CONFIG = "data/mlb/ml_asof/p3_candidate_config.json"
CLOSES = "data/research/form_matchup/mlb_2026_dk_closes.csv"
SCORER = "engine/score_and_calibrate.py"
FEATURES = "data/backfill/mlb/2026/features.csv"
PARKS = "data/backfill/mlb/2026/park_factors.json"
MODEL_REGISTRY = "harness/model_registry.py"
SCORER_ID = "ml.v13_1.hfa1005.scorer.s7n4000"
JUL18 = "data/mlb/odds/2026-07-18_close.json"
JUL19 = "data/mlb/odds/2026-07-19_board.json"
SCHEDULE_URL = ("https://statsapi.mlb.com/api/v1/schedule?sportId=1&season=2026&gameTypes=R"
                "&startDate=2026-03-25&endDate=2026-07-19")
SCHEDULE_RAW_SHA256 = "ab98594e9764b1e14e13593d5a26708852030077001374a53d84125b27de977b"
SOURCES = {
    CLOSES: "7e8cbc1aff3b0d01279561d04a6cef6a6d02b53bad827c4dad7f1e4a3840f22d",
    SCORER: "16f7a7ca08a54eaf6764d7eac1a79507a321e629e9a662e29a3a216dfae08303",
    FEATURES: "b3c57fb2cff42100bb3fd6b3ba138e73c10d365b9fd9ff67ecaff68b0757221f",
    PARKS: "f99f38b1042b0771ae850dc9aa506498c14e963064b72e110371ea9b48420793",
    MODEL_REGISTRY: "74a0afa743fdbef8fd619019aa2472e28cc209c2a74929369d5ad4b063041ff1",
    SCHEDULE: "ce4fbf9fd66ef6a8ffef4997cd018aea4bbaefa04c2c89861b24b88dad801278",
    REPLAY: "f6d1ff6172cf98a93207483e360151a579bd916e88859d8093b6fa80db5177e6",
    P4_CONFIG: "eede422d0659e485ecdfefb40938aaab5d705bd1aa873720460977cd7a573f47",
    JUL18: "8716ebe1cac435bf505d77bef252c0db7efd72eca366faa1cc4af455a3a21eba",
    JUL19: "92c64e4f82576a26cbb2ec3f63f139cf89909fbc30121f4e8fc1175def348d02",
}
BASELINE_ID = "ml.v13_1.hist_replay.hfa1005.n30000.rng_gamePk"
P4 = "ml.d_logistic_2f.p4.cfg132523ac"
EVAL_SEASONS = ("2026-07-07_to_2026-07-19",)
EVAL_WINDOWS = {EVAL_SEASONS[0]: ("2026-07-07", "2026-07-19")}
RATE_DESCRIPTION = ("Full-game runs scored/allowed per game. The V13 parent is the retained 30,000-draw "
                    "historical gamePk-seeded replay. P4 is the frozen two-factor deterministic arm. "
                    "Its pre-2026-06-29 fitted-sample probabilities are withheld. Pitcher, park and "
                    "bullpen changes are not separately identified by the recent-runs challenger.")
PRICE_DESCRIPTION = ("Two dated DraftKings boards, July 18 and 19. Only pre-start observations, both "
                     "American prices and a unique date/oriented team match qualify. Contaminated "
                     "results.csv close columns and ambiguous doubleheader prices are excluded. The independent closing "
                    "population uses ESPN-published, paired full-game DraftKings closing prices. Its exact "
                    "schedule/teams/final crosswalk has no observation clock. Closing and pregame vintages are reported separately.")
SETTLEMENT_HELD = {"ats": "V13 lacks qualified full-game extra-inning run-line settlement",
                   "total": "V13 lacks qualified full-game extra-inning total settlement"}
# Explicit dispositions for every MLB id in the pinned model registry.
UNAVAILABLE_MODELS = {
    "ml.v13_1.hfa1005.noisestudy.measurement": "Non-forecasting: repeats simulation streams to measure Monte Carlo noise.",
    "ml.v13_1.form_ablation.measurement": "Non-forecasting: measures an already frozen V13 sensitivity to altered historic form.",
    "ml.v13_1.form_refresh_diff.measurement": "Non-forecasting: attributes changes between two historical card revisions.",
    "ml.v13_1.card_render.rendering": "Non-forecasting: renders saved output, with no independent numerical forecast.",
    "ml.v14_starter.rlog.shadow": "Non-forecasting under its registered one-shot shadow contract. Completed study retains aggregate scores, not event probabilities. Its pinned dataset c3cc13d3 differs from the current 9cfc539d archive.",
    "ml.v13_1.p2eval.hfa_param.n4000.per_row_reset": "June 29 through July 19 is explicitly excluded by this runner. Its dated summaries have no event-level probability table for this evaluation window.",
    "ml.v13_1.p4fwd.hfa1005.n4000.rng_gamePk": "The forward reference is bound to the P4 per-game prospective input contract; its recorded prospective games begin after this evaluation window.",
    "ml.v13_1.hfa103.backtest.s1319n40000": "Reads hardcoded July 18 TEAM/SP inputs; no earlier same-procedure population to fit form adjustments.",
    "hist.calibrate_n26": "Dated calibration fitted on July 17–18 outcomes inside the evaluation window; lacks earlier training forecasts.",
    "hist.v13_1_pooled": "July 17–18 pooled validation has no earlier event-level comparison cohort.",
    "hist.v13_2_pitcher_index": "July 18-only pitcher-index stress test lacks matching historical pitcher-vs-roster splits before the evaluation window.",
    "hist.card_2026_07_19": "Dated July 19 single-slate script lacks earlier same-procedure controls.",
    "hist.card_2026_07_20": "Single July 20 slate falls outside this study and lacks earlier same-procedure controls.",
    "hist.park_compare": "Historical July 17–18 park-factor comparison lacks an earlier per-event forecast population.",
    **{arm: "September 30 postseason context archive has no prior postseason training cohort on the July regular-season evaluation population."
       for arm in ("mlb.postseason.context.workload.v2", "mlb.postseason.context.lineup.v3",
                   "mlb.postseason.context.bullpen.v4", "mlb.postseason.context.temperature.v5")},
    "mlb.v13.current_input.research.v1": "Current package has a different model/RNG/input contract from the 30K archived replay.",
    "ml.v13_1.hfa1005.card.s722n30000": "Dated prospective card selections use a separate RNG stream and begin after the July evaluation window.",
    "ml.v13_1.hfa1005.card.s722n30000.per_game_reset": "Dated prospective card selections begin after the July evaluation window.",
}
EAST = ZoneInfo("America/New_York")
# Supported spellings from the two pinned ESPN boards, keyed by official team id.
ABBR = {108:"LAA",109:"ARI",110:"BAL",111:"BOS",112:"CHC",113:"CIN",114:"CLE",115:"COL",
        116:"DET",117:"HOU",118:"KC",119:"LAD",120:"WSH",121:"NYM",133:"ATH",134:"PIT",
        135:"SD",136:"SEA",137:"SF",138:"STL",139:"TB",140:"TEX",141:"TOR",142:"MIN",
        143:"PHI",144:"ATL",145:"CHW",146:"MIA",147:"NYY",158:"MIL"}
FIELDS = ("game_pk", "official_date", "start", "resumed", "home_id", "away_id", "home", "away",
          "home_score", "away_score")


def extract(path):
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != SCHEDULE_RAW_SHA256:
        raise ValueError("MLB historical source changed")
    output = io.StringIO()
    writer = csv.DictWriter(output, FIELDS, lineterminator="\n")
    writer.writeheader()
    seen = set()
    for day in json.loads(raw)["dates"]:
        for g in day["games"]:
            if g["gameType"] != "R" or g["status"]["detailedState"] not in ("Final", "Completed Early") or g.get("resumeDate"):
                continue
            if g["gamePk"] in seen:
                raise ValueError("duplicate MLB final")
            seen.add(g["gamePk"])
            record = dict(game_pk=g["gamePk"], official_date=g["officialDate"], start=g["gameDate"],
                          resumed=g.get("resumedFrom", ""))
            for side in ("home", "away"):
                team = g["teams"][side]
                record.update({side:team["team"]["name"], side+"_id":team["team"]["id"],
                               side+"_score":team["score"]})
            writer.writerow(record)
    return output.getvalue().encode()


def _read(path):
    raw = (ROOT / path).read_bytes()
    if sha256(raw).hexdigest() != SOURCES[path]:
        raise ValueError("unreviewed MLB input: " + path)
    return raw


def build_closes(native_schedule, cache):
    # The 13 scoreboards were downloaded once each, from the public ESPN MLB endpoint
    # /apis/site/v2/sports/baseball/mlb/scoreboard?dates=YYYYMMDD. Event prices
    # are its public /v2/sports/baseball/leagues/mlb/events/ID/competitions/ID/odds.
    native = {(r["home"],r["away"], datetime.fromisoformat(r["start"]),int(r["home_score"]),int(r["away_score"])):r
              for r in native_schedule}
    events = {}
    for day in range(7,20):
        board = (Path(cache)/f"202607{day:02}.json").read_bytes()
        for event in json.loads(board)["events"]:
            if not event["status"]["type"]["completed"] or event["season"]["type"] != 2:
                continue
            if event["id"] in events:
                raise ValueError("duplicate ESPN event")
            events[event["id"]] = (event,sha256(board).hexdigest())
    out=io.StringIO()
    writer=csv.writer(out,lineterminator="\n")
    writer.writerow(("espn_event","schedule_hash","price_hash","game_pk","home_ml","away_ml","status"))
    for eid,(event,board_hash) in sorted(events.items()):
        competition, = event["competitions"]
        if competition["id"] != eid:
            raise ValueError("ESPN competition mismatch")
        sides={s["homeAway"]:s for s in competition["competitors"]}
        h,a=sides["home"],sides["away"]
        lookup=(h["team"]["displayName"],a["team"]["displayName"], datetime.fromisoformat(event["date"]),
                int(h["score"]),int(a["score"]))
        g=native.get(lookup)
        raw=(Path(cache)/(eid+".json")).read_bytes()
        price_hash=sha256(raw).hexdigest()
        providers=[q for q in json.loads(raw)["items"] if q["provider"]["id"]=="100" and q["provider"]["name"]=="DraftKings"]
        ml=[None,None]
        reason="NO_EXACT_SCHEDULE" if not g else "NO_TWO_SIDED_CLOSE"
        if g and providers:
            if len(providers)!=1:
                raise ValueError("duplicate MLB bookmaker")
            q=providers[0]
            if q.get("$ref") and urlsplit(q["$ref"]).path.split("/")[-5:] != [eid,"competitions",eid,"odds","100"]:
                raise ValueError("MLB price/event conflict")
            for i,side in enumerate(("home","away")):
                info=q[side+"TeamOdds"]
                if urlsplit(info["team"]["$ref"]).path.split("/")[-1]!=sides[side]["team"]["id"]:
                    raise ValueError("MLB price/side conflict")
                price=info.get("close",{}).get("moneyLine",{}).get("american")
                if price is not None and price.lstrip("+-").isdigit() and abs(int(price))>=100:
                    ml[i]=int(price)
            if None not in ml:
                reason="MATCHED"
        writer.writerow((eid,board_hash,price_hash,g["game_pk"] if g else "",*(ml if reason=="MATCHED" else (None,None)),reason))
    return out.getvalue().encode()



def _closing():
    records = list(csv.DictReader(io.StringIO(_read(CLOSES).decode())))
    matched = [r for r in records if r["status"] == "MATCHED"]
    prices = {r["game_pk"]:{"home_ml":int(r["home_ml"]), "away_ml":int(r["away_ml"])} for r in matched}
    if len(prices) != len(matched):
        raise ValueError("duplicate MLB closing-price crosswalk")
    return prices


def _quotes():
    quotes = {}
    for path, day, hf, af in ((JUL18, "2026-07-18", "ml_home_cur", "ml_away_cur"),
                              (JUL19, "2026-07-19", "ml_home", "ml_away")):
        board = json.loads(_read(path))
        for line in board["events"]:
            name = line["matchup"]
            if " " in name or line.get(hf) is None or line.get(af) is None:
                continue
            pair = (day, name)
            if pair in quotes:
                raise ValueError("duplicate MLB quote")
            hp, ap = int(line[hf]), int(line[af])
            if min(abs(hp), abs(ap)) < 100:
                raise ValueError("invalid American price")
            quotes[pair] = (datetime.fromisoformat(board["capture_time_utc"]), hp, ap)
    return quotes


def _control(g, r):
    if not r:
        return None, None, None, None
    home, away = int(g["home_score"]), int(g["away_score"])
    if (r["home"], r["away"], r["date"], r["outcome"]["actual_total"], r["outcome"]["actual_margin"],
        r["outcome"]["home_win"], r["sims_per_game"], r["game_seed"]) != (
        g["home"], g["away"], g["official_date"], home+away, home-away, int(home>away),
        30000, 722+int(g["game_pk"])):
        raise ValueError("MLB replay identity conflict: " + g["game_pk"])
    if g["resumed"]:
        return None, None, None, None
    v13 = r["v13"]
    p4 = r["candidate_p_home"] if r["date"] >= "2026-06-29" else None
    # The quoted market settlement is unsupported. These two outputs are points only.
    return v13["p_home"], v13["proj_home"] - v13["proj_away"], v13["proj_total"], p4


def load_archive():
    _read(P4_CONFIG)
    schedule = list(csv.DictReader(io.StringIO(_read(SCHEDULE).decode())))
    controls = {}
    for line in _read(REPLAY).splitlines():
        r = json.loads(line)
        if r["gamePk"] in controls:
            raise ValueError("duplicate MLB replay")
        controls[r["gamePk"]] = r
    pairs = Counter((r["official_date"],r["home_id"],r["away_id"]) for r in schedule)
    quotes = _quotes()
    closing = _closing()
    rows = []
    for g in schedule:
        p, margin, total, p4 = _control(g, controls.pop(g["game_pk"], None))
        start = datetime.fromisoformat(g["start"])
        observed_day = start.astimezone(EAST).date().isoformat()
        boundary = datetime.combine(datetime.fromisoformat(g["official_date"]).date(), time(), EAST)
        home, away = int(g["home_score"]), int(g["away_score"])
        pair = (g["official_date"],g["home_id"],g["away_id"])
        matchup = ABBR[int(g["away_id"])] + "@" + ABBR[int(g["home_id"])]
        quote = quotes.get((g["official_date"],matchup))
        hp = ap = None
        if quote and pairs[pair] == 1 and quote[0] < start:
            hp, ap = quote[1:]
        rows.append(dict(event_id="MLB:"+g["game_pk"], date=observed_day, season="2026",
                         start_utc=start.isoformat(), history_before_utc=boundary.astimezone(timezone.utc).isoformat(),
                         home=g["home"], away=g["away"], home_score=home, away_score=away,
                         home_rate=home, away_rate=away, base_p=p, base_margin=margin, base_total=total,
                         home_ml=hp, away_ml=ap, home_spread=None, total_line=None,
                         closing_prices=closing.pop(g["game_pk"],{"home_ml":None,"away_ml":None}),
                         models={P4:{"p":p4,"margin":None,"total":None}}))
    if controls or closing:
        raise ValueError("MLB controls or prices absent from official schedule")
    return rows

def _score_raw(archive_rows):
    """The scorer has a sequential random stream and writes a calibration summary.
    Run its exact source in a private work directory. Only the raw probabilities
    are admitted: the random-split calibration uses labels across the date fold.
    """
    _read(SCORER)
    with TemporaryDirectory() as temp:
        work=Path(temp)
        for src in (FEATURES, PARKS):
            dest=work/src
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(_read(src))
        with chdir(work):
            data=runpy.run_path(str(ROOT/SCORER))
    # This is the original producer's eligible CSV order; its simulation stream
    # must traverse every earlier eligible row, even if the study later excludes it.
    kept=[]
    for r in data["rows"]:
        f=json.loads(r["features"])
        if f["away_sp"] and f["home_sp"]:
            kept.append(r)
    if len(kept)!=len(data["probs"]):
        raise ValueError("MLB scorer row stream mismatch")
    by_id={g["event_id"]:g for g in archive_rows}
    for r,p in zip(kept,data["probs"]):
        g=by_id["MLB:"+r["gamePk"]]
        if (g["home"],g["away"],int(r["home_win"]),int(float(r["margin"])),int(float(r["total"]))) != (
            r["home"],r["away"],int(g["home_score"]>g["away_score"]),
            g["home_score"]-g["away_score"],g["home_score"]+g["away_score"]):
            raise ValueError("MLB scorer identity conflict")
        if g["date"] == r["date"]:
            g["models"][SCORER_ID]={"p":float(p),"margin":None,"total":None}


def load():
    rows=load_archive()
    _read(MODEL_REGISTRY)
    _score_raw(rows)
    return rows

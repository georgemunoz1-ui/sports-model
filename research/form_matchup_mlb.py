"""Historical MLB V13 and P4 controls against official regular-season finals.

The trimmed MLB Stats API schedule is a derivative of the URL and hash below.
Fields retained: native gamePk, team IDs/names, original date, actual scheduled
start/resumption, status, final score. The final copy of a suspended game enters
subsequent history on the day play resumed. No price is borrowed across a
doubleheader; ambiguous or post-start quotes are excluded.
"""
import csv
from collections import Counter
from datetime import datetime, time, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SCHEDULE = "data/research/form_matchup/mlb_regular_season_2026.csv"
REPLAY = "data/mlb/evaluations/v13_full_30k.jsonl"
P4_CONFIG = "data/mlb/ml_asof/p3_candidate_config.json"
JUL18 = "data/mlb/odds/2026-07-18_close.json"
JUL19 = "data/mlb/odds/2026-07-19_board.json"
SCHEDULE_URL = ("https://statsapi.mlb.com/api/v1/schedule?sportId=1&season=2026&gameTypes=R"
                "&startDate=2026-03-25&endDate=2026-07-19")
SCHEDULE_RAW_SHA256 = "ab98594e9764b1e14e13593d5a26708852030077001374a53d84125b27de977b"
SOURCES = {
    SCHEDULE: "ce4fbf9fd66ef6a8ffef4997cd018aea4bbaefa04c2c89861b24b88dad801278",
    REPLAY: "f6d1ff6172cf98a93207483e360151a579bd916e88859d8093b6fa80db5177e6",
    P4_CONFIG: "eede422d0659e485ecdfefb40938aaab5d705bd1aa873720460977cd7a573f47",
    JUL18: "8716ebe1cac435bf505d77bef252c0db7efd72eca366faa1cc4af455a3a21eba",
    JUL19: "92c64e4f82576a26cbb2ec3f63f139cf89909fbc30121f4e8fc1175def348d02",
}
BASELINE_ID = "mlb.v13.historical_replay.s722.n30000.gamepk_seed"
P4 = "ml.d_logistic_2f.p4.cfg132523ac"
EVAL_SEASONS = ("2026-07-07_to_2026-07-19",)
EVAL_WINDOWS = {EVAL_SEASONS[0]: ("2026-07-07", "2026-07-19")}
RATE_DESCRIPTION = ("Full-game runs scored/allowed per game. The V13 parent is the retained 30,000-draw "
                    "historical gamePk-seeded replay. P4 is the frozen two-factor deterministic arm. "
                    "Its pre-2026-06-29 fitted-sample probabilities are withheld. Pitcher, park and "
                    "bullpen changes are not separately identified by the recent-runs challenger.")
PRICE_DESCRIPTION = ("Two dated DraftKings boards, July 18 and 19. Only pre-start observations, both "
                     "American prices and a unique date/oriented team match qualify. Contaminated "
                     "results.csv close columns and ambiguous doubleheader prices are excluded.")
SETTLEMENT_HELD = {"ats": "V13 lacks qualified full-game extra-inning run-line settlement",
                   "total": "V13 lacks qualified full-game extra-inning total settlement"}
UNAVAILABLE_MODELS = {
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


def load():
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
                         models={P4:{"p":p4,"margin":None,"total":None}}))
    if controls:
        raise ValueError("MLB forecasts absent from official schedule")
    return rows

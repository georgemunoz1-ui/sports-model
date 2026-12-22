"""Verify the original incident's retrospective evidence without backdating intake."""
from hashlib import sha256
import json
from pathlib import Path
from scripts.recovery_intake import check, utc, read_pinned

BASE = Path("docs/releases/2026-12-21-recovery")
INDEX = "a2d1f7c2cdfc389cd60bd2e23108f20ab50c8f1a1ad51850094028cc8aa0fe6f"
INCIDENT = "5c58f36bbe46ebf688534692fe7c2f2f71935406723daabca1b733b87237b262"
BOOK = "59cb6ccde0997d35b747979bc16b9a4abedbd68ee46df840afa1ee3aa9d1ce14"
JOB = "RJ-005-WNBA-FEATURE-PIPELINE"


def verify(root):
    base = root / BASE
    data = read_pinned(base/"manifest.json", INDEX)
    games = read_pinned(root/data["event_reference"], INCIDENT)["games"]
    book = read_pinned(base/"postgame.json", BOOK)
    for name, doc in [*data["documents"].items(), (book["document"], book)]:
        path = base/name
        check(not path.is_symlink() and sha256(path.read_bytes()).hexdigest() == doc["sha256"],
              "REPORT_DIGEST " + name)
        check(utc(doc["pdf_creation_utc"]) < utc(doc["retrieved_utc"]), "CAPTURE_CLOCK")
    expected = {(s.split()[1],team) for s in games for team in s.split()[0].split(":")[1].split("@")}
    ids = set()
    coverage = {}
    for row in data["slots"]:
        event, team = row["event_id"], row["team"]
        identity = event, team
        check(identity in expected and identity not in ids, "TEAM_EVENT")
        ids.add(identity)
        check(any(g.startswith("wnba:"+row["matchup"]+" "+event+" tip ") for g in games), "MATCHUP")
        doc = data["documents"][row["document"]]
        tip = utc(row["tip_utc"])
        check(utc(doc["pdf_creation_utc"]) < tip < utc(doc["retrieved_utc"]), "ARCHIVE_CLOCK")
        if row["status"] == "TEAM_SECTION_PRESENT":
            check(bool(row["players"]), "EMPTY_SECTION")
            coverage[team] = "ARCHIVE_ONLY"
        else:
            check((event,team)==(book["event_id"],book["team"]) and row["players"] is None
                  and tip < utc(book["pdf_creation_utc"]) and book["pregame_eligible"] is False,
                  "POSTGAME_SCOPE")
            coverage[team] = "UNRESOLVED_TEAM_OMITTED"
    check(len(ids)==6 and ids == expected, "CENSUS")
    return dict(teams=coverage, archive_sections=sum(v=="ARCHIVE_ONLY" for v in coverage.values()),
                index_sha256=INDEX, prior_to_tip_captures=0, credited_pregame_units=0,
                eligible_for_features=False, eligible_for_grading=False, action_authority=False)


if __name__ == "__main__":
    print(json.dumps(verify(Path(__file__).resolve().parents[1]), indent=2))

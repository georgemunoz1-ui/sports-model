"""TEST_ONLY normalized fixtures. Run python3 -B -m unittest -v input_tests."""
import copy
import unittest

from input_checks import SETTLEMENTS, MINUTES, receipt_digest, validate_event

FIT = "f" * 64


def fixture(league):
    start = "2031-01-01T18:00:00Z"
    division = "MENS_D1" if league == "CBB" else league
    e = dict(event_id="TEST_ONLY", league=league, start=start, cutoff="2031-01-01T17:00:00Z",
             neutral=False, home_id="A", away_id="B", status="SCHEDULED",
             settlement=SETTLEMENTS[league][0], season_type="REGULAR", week=2, schedule_week=2,
             home_division=division, away_division=division, ncaa_tip=start,
             fit_league=league, availability_fit_sha256=FIT)
    for side in ("home", "away"):
        tid = e[side + "_id"]
        roles = {"NHL": ["G", "G", "SKATER"], "MLB": ["P"] + ["BAT"] * 9,
                 "MLS": ["GK"] + ["FIELD"] * 10, "NFL": ["QB","QB","OL","DEF"],
                 "FBS": ["QB", "QB"], "FCS": ["QB", "QB"]}.get(league, ["ROTATION"] * 6)
        players = [dict(id=f"{tid}{i}", role=role, status="IN") for i, role in enumerate(roles)]
        if league in MINUTES:
            for i, p in enumerate(players):
                p["minutes"] = MINUTES[league] if i < 4 else MINUTES[league] / 2
        if league == "MLB":
            players[0].update(runs_per_nine=4.0, pitch_limit=80)
        e[side] = dict(event_id=e["event_id"], league=league, source="TEST_ONLY",
                       team_id=tid, observed="2031-01-01T16:00:00Z", retrieved="2031-01-01T16:30:00Z",
                       players=players, starter_id=tid+"0", backup_id=tid+"1",
                       lineup=[p["id"] for p in players[(1 if league == "MLB" else 0):]])
    return e


def pins(e):
    return {s: receipt_digest(e[s]) for s in ("home", "away")}


def check(e):
    return validate_event(e, receipt_pins=pins(e), fit_sha256=FIT, max_age_seconds=3600)


class InputChecks(unittest.TestCase):
    def test_profiles(self):
        self.assertEqual(set(SETTLEMENTS), set("NBA CBB NFL FBS FCS NHL WNBA MLB MLS".split()))
        for league in SETTLEMENTS:
            with self.subTest(league=league):
                e = fixture(league)
                before = copy.deepcopy(e)
                result = check(e)
                self.assertEqual(e, before)
                self.assertEqual(result["structure"], "CONSISTENT")
                self.assertEqual(result["availability"], "CONSISTENT")
                self.assertEqual(result["feature_use"], "UNVERIFIED")
                self.assertFalse(result["action_authority"])
                e["settlement"] = "UNSUPPORTED"
                self.assertIn("SETTLEMENT", check(e)["structure_issues"])
                e["away"]["observed"] = "2031-01-01T15:59:59Z"
                self.assertIn("away.AVAILABILITY_STALE", check(e)["availability_issues"])

    def test_independent_pins(self):
        e = fixture("NBA")
        p = pins(e)
        e["away"]["source"] = "REVISED"
        errors = validate_event(e, receipt_pins=p)["availability_issues"]
        self.assertIn("away.RECEIPT_DIGEST", errors)
        self.assertIn("AVAILABILITY_FIT_UNBOUND", errors)
        self.assertIn("FRESHNESS_POLICY_MISSING", errors)
        e["away"]["team_id"] = e["home_id"]
        self.assertIn("away.RECEIPT_BINDING", check(e)["availability_issues"])

    def test_structure(self):
        for league, changes, reason in [
                ("CBB", {"ncaa_tip":None}, "TIP_RECONCILIATION_REQUIRED"),
                ("CBB", {"away_division":"D2"}, "DIVISION_PAIR"),
                ("FBS", {"away_division":"FCS"}, "DIVISION_PAIR"),
                ("FCS", {"home_division":"FBS"}, "DIVISION_PAIR"),
                ("FBS", {"week":1,"schedule_week":1}, "WEEK_SCOPE"),
                ("FBS", {"season_type":"BOWL"}, "POSTSEASON_OUTSIDE_PROFILE"),
                ("NFL", {"season_type":"POSTSEASON"}, "NFL_TIE_RULE"),
                ("NFL", {"week":True}, "WEEK_SCOPE"),
                ("MLS", {"cutoff":"2031-01-01T18:00:00Z"}, "PREGAME_WINDOW")]:
            with self.subTest(league=league, reason=reason):
                self.assertIn(reason, check(fixture(league) | changes)["structure_issues"])

    def test_distinguish_unavailable_from_team_only(self):
        e = fixture("CBB")
        del e["home"]
        result = validate_event(e)
        self.assertEqual(result["structure"], "CONSISTENT")
        self.assertIn("home.RECEIPT_MISSING", result["availability_issues"])

    def test_minutes(self):
        for league in MINUTES:
            for value in [True, -1, MINUTES[league] + 1]:
                e = fixture(league)
                e["home"]["players"][0]["minutes"] = value
                self.assertIn("home.PLAYER_MINUTES_OR_ROLE", check(e)["availability_issues"])
            e = fixture(league)
            e["home"]["players"][0]["status"] = "OUT"
            self.assertIn("home.ROTATION_MINUTES", check(e)["availability_issues"])
        e = fixture("WNBA")
        e["fit_league"] = "NBA"
        self.assertIn("AVAILABILITY_FIT_UNBOUND", check(e)["availability_issues"])

    def test_lineups(self):
        for league in ("NFL", "FBS", "FCS", "NHL"):
            e = fixture(league)
            e["home"]["backup_id"] = e["home"]["starter_id"]
            self.assertIn("home.BACKUP_NOT_BOUND", check(e)["availability_issues"])
            e["away"]["players"][0]["status"] = "PROVISIONAL"
            self.assertIn("away.STARTER_NOT_BOUND", check(e)["availability_issues"])
        e = fixture("MLB")
        e["home"]["players"][0]["pitch_limit"] = 0
        self.assertIn("home.PITCHER_QUALITY_WORKLOAD", check(e)["availability_issues"])
        for league in ("MLB", "MLS"):
            e = fixture(league)
            e["away"]["lineup"][1] = e["away"]["lineup"][0]
            self.assertIn("away.LINEUP", check(e)["availability_issues"])
        e = fixture("MLS")
        e["home"]["players"][0]["role"] = "FIELD"
        self.assertIn("home.GOALKEEPER", check(e)["availability_issues"])

    def test_chronology_and_identity(self):
        e = fixture("NFL")
        for stamp in ("2031-01-01T16:30:00", "2031-01-01T17:00:01Z", "2031-01-01T15:00:00Z"):
            e["home"]["retrieved"] = stamp
            self.assertIn("home.RECEIPT_CHRONOLOGY", check(e)["availability_issues"])
        e["away"]["players"][0]["id"] = "A0"
        self.assertIn("away.DUPLICATE_PLAYER", check(e)["availability_issues"])
        self.assertEqual(validate_event(None)["structure"], "HOLD")


if __name__ == "__main__":
    unittest.main()

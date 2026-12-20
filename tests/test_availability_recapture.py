from unittest.mock import patch
from scripts import capture_availability_reports as reports


def test_only_upcoming_summaries_are_fetched():
    for league in ("nba", "nhl"):
        games = [dict(event_id=f"{league.upper()}:{n}", home_id="1", away_id="2",
                      away_team="Away", home_team="Home", start_time_utc=f"2026-12-20T{n}:00:00Z")
                 for n in (15, 16, 17)]
        with patch.object(reports, "writer_clock", return_value="2026-12-20T16:00:00Z"), \
             patch.object(reports, "capture", return_value={"status": "FAILED", "reason": "TEST"}) as capture:
            rows = reports.collect(league, games, None)
        assert len(rows) == 3 and capture.call_count == 1
        assert capture.call_args.args[-1].endswith("?event=17")
        assert [item["hold"]["reason"] for item in rows.values()] == ["POST_START", "POST_START", "TEST"]

import datetime as dt

import pytest

from scripts import daily_card_workflow as d, source_bowl_personnel as b

KICK = d.instant("2026-12-24T19:30:00Z")
NOW = d.instant("2026-12-24T08:12:00Z")
DEPTH = b"""<title>2026 Wyoming Cowboys Football Depth Chart | Ourlads.com</title>
<a id="ctl00_phContent_hNgOpp">Tulane</a>
<span id="ctl00_phContent_spNgDate">Thu. Dec 24th 2:30PM</span>
<div id="ctl00_phContent_DateUpd">Updated: 11/29/2026 2:33PM ET | Stats</div>
<tr><td>QB</td><td>14</td><td><a href='https://www.ourlads.com/ncaa-football-depth-charts/player/test/123'>Sample, Player</a></td></tr>"""
DIRECTORY = (b"<div class='ncaa-tm-school'>Wyoming</div><div class='ncaa-tm-nick'>Cowboys</div>"
             b"<div class='ncaa-tm-links'><a href='depth-chart.aspx?s=wyoming&id=92568'>Depth Chart</a>")


def test_team_directory_ambiguous_or_injected_path_rejected():
    assert b._directory(DIRECTORY)["Wyoming"][1] == b.DIRECTORY+"depth-chart/wyoming/92568"
    assert not b._directory(DIRECTORY + DIRECTORY.replace(b"92568", b"11111"))
    assert not b._directory(DIRECTORY.replace(b"wyoming", b"../dummy"))


def test_update_is_distinct_from_retrieval():
    rec = b._depth(DEPTH, "Wyoming", "Cowboys", "Tulane", KICK, NOW, 2026)
    assert rec["first_listed"] == "Player Sample"
    assert rec["chart_updated_utc"] == "2026-11-29T19:33:00+00:00"
    assert rec["chart_age_hours"] > 500
    assert rec["status"] == "DEPTH_ORDER_ONLY"


@pytest.mark.parametrize("old,new", [(b"Wyoming", b"Duke"), (b"Tulane", b"Liberty"),
    (b"2:30PM", b"2:31PM"), (b"QB", b"RB"), (b"11/29/2026", b"12/25/2026"),
    (b"2026 Wyoming", b"2025 Wyoming")])
def test_bad_chart_held(old, new):
    with pytest.raises(ValueError):
        b._depth(DEPTH.replace(old, new), "Wyoming", "Cowboys", "Tulane", KICK, NOW, 2026)


def test_no_join_after_kick():
    with pytest.raises(ValueError):
        b._depth(DEPTH, "Wyoming", "Cowboys", "Tulane", KICK, KICK, 2026)


def test_live_pins_bind_unique_prestart_events_and_keep_uncertainty():
    notes = d.read(b.INDEX)
    assert len({(r["event_id"], r["team_id"]) for r in notes}) == len(notes)
    for n in notes:
        assert n["team_id"] in {n["home_id"], n["away_id"]}
        assert d.instant(n["pdf_created_utc"]) < d.instant(n["first_retrieved_utc"]) < d.instant(n["start_utc"])
        assert d.SHA.fullmatch(n["sha256"])
        event = dict(n, start_time_utc=n["start_utc"])
        assert b._notes(event, n["team_id"]) == n
        assert b._notes(dict(event, venue_id=0), n["team_id"]) is None
    assert len(next(r for r in notes if r["team_id"] == 2751)["qbs"]) == 3


@pytest.mark.parametrize("mode", ["good", "drift", "duplicate", "late", "conflict", "or"])
def test_replay_retains_holds_and_quarantines_drift(tmp_path, monkeypatch, mode):
    root = tmp_path
    note = next(r for r in d.read(b.INDEX) if r["team_id"] == 2751)
    raw = b"%PDF-test"
    note.update(sha256=b.digest(raw), qb_role="OR_LIST" if mode=="or" else "DEPTH_ORDER",
                qbs=["Other Starter" if mode=="conflict" else "Player Sample"])
    monkeypatch.setattr(b, "INDEX", root / "index.json")
    d.write(b.INDEX, [note])
    records = []
    for name, url, data in [("directory.html", b.DIRECTORY, DIRECTORY),
              ("401874415-2751.html", b._directory(DIRECTORY)["Wyoming"][1], DEPTH),
              ("401874415-2751.pdf", note["url"], raw)]:
        path = "binary/" + b.PREFIX + name
        (root / path).parent.mkdir(exist_ok=True, parents=True)
        (root / path).write_bytes(data)
        records.append(dict(name=b.PREFIX+name, path=path, status="CAPTURED", url=url, final_url=url,
                            http_status=200, sha256=b.digest(data), provider_publication_utc=None,
                            requested_at_utc=NOW.isoformat(), retrieved_at_utc=NOW.isoformat()))
    if mode=="duplicate":
        records.append(records[-1])
    elif mode=="late":
        records[-1]["retrieved_at_utc"] = KICK.isoformat()
    elif mode=="drift":
        (root / records[-1]["path"]).write_bytes(raw+b"revision")
        records[-1]["sha256"] = b.digest(raw+b"revision")
    d.write(root / "report.json", dict(binary_sources=records, created_at_utc=NOW.isoformat()))
    detail = dict(season=2026, evaluated_at_utc=NOW.isoformat(),
                  recovery_artifact_binding=dict(report_sha256=d.digest(root/"report.json"),
                                                 started_at_utc=(NOW-dt.timedelta(seconds=1)).isoformat()))
    event = dict(event_id=note["event_id"], home="Tulane", away="Wyoming", home_id=2655,
                 away_id=2751, venue_id=3971, start_time_utc=note["start_utc"], status="SCORING_PRIORS_ONLY")
    result = b.inventory(root, detail, [event])
    ctx = event["personnel"]["2751"]
    assert result["depth_charts"] == 1 and not result["numerical_model_use"]
    assert result["verified_starting_qbs"] == 0 and ctx["starting_qb_absent"] is None
    assert ctx["offense_absent_share"] is None and ctx["defense_absent_share"] is None
    if mode in {"duplicate", "late", "drift"}:
        assert result["university_notes"] == 0 and "university_error" in ctx
    else:
        assert result["university_notes"] == 1
        assert ctx["qb_comparison"] == {"good":"FIRST_LISTED_AGREES_ONLY","conflict":"DEPTH_ORDER_CONFLICT",
                                         "or":"OR_LIST"}[mode]
    event.pop("personnel")
    event["status"] = "SCHEDULE_CONFLICT"
    assert b.inventory(root, detail, [event])["teams"] == 0
    assert "personnel" not in event

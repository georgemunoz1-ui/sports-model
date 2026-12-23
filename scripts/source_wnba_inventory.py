"""Daily WNBA calendar reconciliation and a separate, non-crediting RJ-005 intake."""
from collections import Counter
from hashlib import sha256
import os
from scripts import daily_card_workflow as d, daily_cfb_scope as scope
from scripts import recovery_intake as intake, rj005_archive as incident, source_wnba_recovery as league


def _calendar(root, report, start, created, year):
    route = league.schedule_url(year)
    kind = "official_schedule" if year == 2026 else "official_calendar"
    rows = [r for r in report["sources"] if r.get("league") == "wnba" and r.get("kind") == kind]
    intake.check(len(rows) == 1, "WNBA_OFFICIAL_RECEIPT_COUNT")
    row = rows[0]
    intake.check(row["url"] == row["final_url"] == route and row["http_status"] == 200
                 and row["status"] == "CAPTURED" and row["parse_status"] == "JSON_PARSED"
                 and start <= d.instant(row["requested_at_utc"]) <= d.instant(row["retrieved_at_utc"]) <= created
                 and row["raw_path"] == "raw/" + row["raw_sha256"] + ".json", "WNBA_OFFICIAL_RECEIPT")
    raw = d.inside(root, row["raw_path"]).read_bytes()
    intake.check(sha256(raw).hexdigest() == row["raw_sha256"], "WNBA_OFFICIAL_DIGEST")
    data = league.parse_schedule(raw, year)
    games = {g["gameId"]: g for block in data["gameDates"] for g in block["games"]}
    receipt = {k: row[k] for k in ("url", "raw_path", "raw_sha256", "retrieved_at_utc")}
    receipt.update(season=year, season_rows=len(games), regular_games=sum(k.startswith("102") for k in games))
    return games, receipt


def _original(games):
    """Bind the dated incident to official team/event IDs, never to a rolling slot."""
    proof = incident.verify(d.ROOT)
    manifest = intake.read_pinned(d.ROOT / incident.BASE / "manifest.json", incident.INDEX)
    rows = []
    for item in manifest["slots"]:
        gid, team = item["event_id"], item["team"]
        game = games[gid]
        sides = [game["awayTeam"], game["homeTeam"]]
        intake.check(item["matchup"] == "@".join(s["teamTricode"] for s in sides)
                     and league._start(game) == intake.utc(item["tip_utc"]), "WNBA_INCIDENT_IDENTITY")
        identifiers = {s["teamTricode"]: str(s["teamId"]) for s in sides}
        doc = manifest["documents"][item["document"]]
        rows.append(dict(event_id=gid, team=team, team_id=identifiers[team], tip_utc=item["tip_utc"],
                         report_sha256=doc["sha256"], retrieved_utc=doc["retrieved_utc"],
                         pdf_created_utc=doc["pdf_creation_utc"], status=proof["teams"][team]))
    return dict(index_sha256=incident.INDEX, team_events=rows, counts=dict(Counter(r["status"] for r in rows)),
                credited_units=0, ordinal_bindings=[], eligible_for_features=False)


def _rolling(games, clock):
    # Optional custodian-approved digest must come from outside the report tree.
    # Neither these files nor the incident archive can authorize their own use.
    pin = os.environ.get("RJ005_CATALOG_SHA256")
    if not pin:
        return dict.fromkeys(intake.SLOTS, "BLOCKED OBLIGATION_CATALOG_UNBOUND")
    folder = d.ROOT / "data/wnba/recovery/rj005"
    intake.check(not folder.is_symlink() and not (folder / "catalog.json").is_symlink(),
                 "WNBA_CATALOG_PATH")
    return intake.inspect_wnba(folder / "catalog.json", pin, folder, clock, games=games)


def retain(recovery, operational, day, output, target, *, clock=None):
    """A provider with no fixtures cannot overrule the season-specific league feed."""
    clock = clock or d.now()
    year = d.validate_date(day, clock).year
    ctx = scope._context()
    report, start, created, binding = scope._bundle(recovery, "recovery", day, clock, ctx)
    _, _, _, op_binding = scope._bundle(operational, "operational", day, clock, ctx)
    games, receipt = _calendar(recovery, report, start, created, year)
    current = {gid: g["gameDateTimeUTC"] for gid, g in games.items()
               if league._start(g).astimezone(d.PACIFIC).date().isoformat() == day}
    observed = {str(rec["event"]["id"]): rec["event"]["date"] for rec in target}
    agrees = sorted(map(d.instant, current.values())) == sorted(map(d.instant, observed.values()))
    status = ("OFFICIAL_AND_PROVIDER_EMPTY" if agrees and not current else
              "STARTS_ONLY_AGREE" if agrees else "SCHEDULE_CONFLICT")
    inventory = dict(schema="research.wnba_inventory.v1", date_pt=day, official_schedule=receipt,
                     operational_binding=op_binding, recovery_binding=binding, status=status,
                     official_starts=current, provider_starts=observed, numerical_model_use=False,
                     action_authority=False, credited_units=0)
    original = {}
    # Historical availability is deliberately independent of today's slate.
    try:
        original, original_receipt = (games, receipt) if year == 2026 else _calendar(
            recovery, report, start, created, 2026)
        inventory["original_incident"] = dict(_original(original), schedule=original_receipt)
    except (KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
        inventory["original_incident"] = dict(status="UNVERIFIED", reason=str(exc)[:160])
    try:
        inventory["rolling_obligations"] = _rolling(original, clock)
    except (KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
        inventory["rolling_obligations"] = dict.fromkeys(intake.SLOTS, "BLOCKED " + str(exc)[:160])
    if agrees and current:
        # Bind new reports to today's actual games independently of the unassigned archive.
        from scripts import source_wnba_pregame as live
        base = output/"wnba-bulletins"
        events = [games[k] for k in sorted(current)]
        binding = dict(schedule_sha256=receipt["raw_sha256"], date_pt=day, producer=ctx)
        try:
            checked = d.now()
            report = live.collect(base,events,checked,binding)
            live.collect(base,events,checked,binding,saved=d.read(base/"report.json"))
            inventory["pregame_reports"] = dict(status="REPLAYED", sha256=d.digest(base/"report.json"),
                                                team_sections=report["team_sections"], numerical_model_use=False)
        except (IndexError, *live.ERRORS) as exc:
            inventory["pregame_reports"] = dict(status="UNVERIFIED", reason=str(exc)[:140])
    else:
        inventory["pregame_reports"] = dict(status="NO_SLATE" if agrees else "SCHEDULE_CONFLICT")
    d.write(output / "wnba-inventory.json", inventory)
    intake.check(agrees, "WNBA_OFFICIAL_PROVIDER_SCHEDULE_CONFLICT")
    return inventory

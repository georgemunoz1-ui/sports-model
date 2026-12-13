"""Strict parser for the NFL weekly game-status article format. Unknown formats fail closed."""
import hashlib
import html
import json
import os
import re
from pathlib import Path

from scripts.card_admission import require, stamp

ABBR = dict(zip(
    "ARI ATL BAL BUF CAR CHI CIN CLE DAL DEN DET GB HOU IND JAX KC LA LAC LV MIA MIN NE NO NYG NYJ PHI PIT SEA SF TB TEN WAS".split(),
    "CARDINALS FALCONS RAVENS BILLS PANTHERS BEARS BENGALS BROWNS COWBOYS BRONCOS LIONS PACKERS TEXANS COLTS JAGUARS CHIEFS RAMS CHARGERS RAIDERS DOLPHINS VIKINGS PATRIOTS SAINTS GIANTS JETS EAGLES STEELERS SEAHAWKS 49ERS BUCCANEERS TITANS COMMANDERS".split(), strict=True))


def words(fragment):
    return " ".join(html.unescape(re.sub("<[^>]*>", "", fragment)).split())


def decode(raw, team, event, url, issued):
    body = raw.decode("utf-8").split("<script>self.__next_f")[0]
    expected = f"https://www.nfl.com/news/nfl-week-{int(event['week'])}-injury-report-{int(event['season'])}-season"
    require(url == expected and f'<link rel="canonical" href="{url}"' in body, "NFL_OFFICIAL_GAME_WEEK")
    require(stamp(issued_at(raw)) == stamp(issued), "NFL_OFFICIAL_REVISION")
    # Bound each heading before looking for a list. A paragraph-only section
    # must never capture the following team's players.
    headings = list(re.finditer(r"<h3\b[^>]*>(.*?)</h3>", body, re.S))
    sections = [body[m.end():headings[i+1].start() if i+1 < len(headings) else len(body)]
                for i,m in enumerate(headings) if words(m[1]) == ABBR[team]]
    require(len(sections) == 1, "NFL_OFFICIAL_TEAM_SECTION")
    section = sections[0].lstrip()
    if re.match(r"<p>No injury designations\.</p>", section):
        return []
    listing = re.match(r"<ul\b[^>]*>(.*?)</ul>", section, re.S)
    require(listing, "NFL_OFFICIAL_TEAM_SECTION")
    players = []
    entries = re.findall(r"<li[^>]*>(.*?)</li>", listing[1], re.S)
    if len(entries) == 1 and words(entries[0]).lower().rstrip(".") == "no game status designations":
        return []
    for li in entries:
        state, names = words(li).split(":",1)
        require(state in {"OUT","QUESTIONABLE","DOUBTFUL"}, "NFL_UNKNOWN_DESIGNATION")
        names = re.sub(r"(^|,\s*)Edge(?=\s)", r"\1EDGE", names.strip())
        # A lone linked player can have a designation without an injury label.
        # Verify the URL and exact displayed name. Never supply an injury.
        linked = re.fullmatch(r'([A-Z]{1,6}) ([^,()]+)', names)
        if linked and re.fullmatch(r"[A-Za-z.'’ -]+", linked[2]):
            anchors = re.findall(r'<a\b[^>]*?href="/players/[a-z0-9-]+"[^>]*>(.*?)</a>', li, re.S)
            if len(anchors) == 1 and words(anchors[0]) == linked[2]:
                players.append(dict(team=team, position=linked[1], full_name=linked[2],
                                    report_status=state, practice_status=None))
                continue
        for entry in re.split(r",\s*(?=[A-Z]{1,6}\s+[^,()]+\s*\()", names.strip()):
            # Some source editions use an opening parenthesis in place of the final closing one.
            # The full match still requires a complete name, position and injury field.
            match = re.fullmatch(r"([A-Z]{1,6})\s+([^(),]+?)\s*\([^()]+[()]\.?", entry.strip())
            require(match, "NFL_UNPARSED_PLAYER")
            pos, name = match.groups()
            players.append(dict(team=team, position=pos, full_name=name.strip(), report_status=state, practice_status=None))
    require(bool(players), "NFL_NO_AFFIRMATIVE_TEAM_REPORT")
    return players


def issued_at(raw):
    body = raw.decode("utf-8").split("<script>self.__next_f")[0]
    times = re.findall(r'<time\s+dateTime="([^"]+)"', body)
    require(bool(times), "NFL_OFFICIAL_REVISION_MISSING")
    return max(times, key=stamp)


def bind_weekly_report(descriptor, source_dir, archive, event, packet, cutoff, model_id):
    """Build the fitted personnel input and retain the exact report used to build it."""
    from copy import deepcopy

    from scripts.card_admission import bound_file, verify_observations, require_fresh_nfl_edition

    event = dict(event, season=packet["base"]["season"], week=packet["base"]["week"])
    key = event["event_id"]
    require(key.split("_") == [str(event["season"]), f'{int(event["week"]):02d}',
                               event["away_team"], event["home_team"]], "NFL_GAME_WEEK_IDENTITY")
    raw = bound_file(source_dir, descriptor["source"])
    receipt_bytes = bound_file(source_dir, descriptor["receipt"])
    receipt = json.loads(receipt_bytes)
    issued = issued_at(raw)
    require_fresh_nfl_edition(issued, cutoff, event["start_time_utc"])

    source, capture = retain(archive, raw), retain(archive, receipt_bytes)
    trace = {"event": event, "event_id": key, "model_id": model_id, "cutoff_utc": cutoff, "teams": []}
    observations = []
    affirmative_empty = []
    for team in (event["away_team"], event["home_team"]):
        players = decode(raw, team, event, receipt["url"], issued)
        if not players:
            affirmative_empty.append(team)
        envelope = {"event_id": key, "team": team, "issued_utc": issued, "start_utc": event["start_time_utc"],
                    "source_url": receipt["url"]}
        normalized = dict(envelope, players=players, raw_sha256=source["sha256"],
                          affirmative_no_designations=not players)
        trace["teams"].append(dict(envelope, source=source, receipt=capture, complete=True,
                                   captured_utc=receipt["fetched_utc"],
                                   normalized=retain(archive, json.dumps(normalized, sort_keys=True).encode())))
        observations.extend({"team": team, "position": p["position"], "player": p["full_name"],
                             "game_status": p["report_status"], "practice": p["practice_status"]} for p in players)
    verify_observations(dict(event, model_id=model_id), trace, archive)
    # Keep the affirmative observation. The pinned fitted adapter builds its team map
    # from player rows and would otherwise treat the empty group as a missing report.
    require(not affirmative_empty, "NFL_AFFIRMATIVE_EMPTY_FITTED_ADAPTER_REQUIRED:" + ",".join(affirmative_empty))
    context = deepcopy(packet["context"])
    personnel = context["personnel"]
    state = personnel["state"]
    # Never discard concurrent practice, reserve or injury facts which this parser cannot bind.
    require(not state.get("injury_observations") and not state.get("reserve_absences"),
            "NFL_COMPOSITE_OFFICIAL_REPORT_ADAPTER_REQUIRED")
    state["injury_observations"] = observations
    state["report_status"] = "OFFICIAL_GAME_STATUS"
    # QB assignments keep their schedule lineage. The added report has its own exact receipt.
    state["official_game_status_capture"] = {"receipt_sha256": capture["sha256"], "captured_utc": receipt["fetched_utc"]}
    return context, trace


def forecast_with_report(adapter, event, context, simulations, **forecast_kwargs):
    """Supply the official observations to the native adapter and bind its actual fitted output."""
    from models.nfl.contextual.recovered_inference import digest
    from scripts.card_admission import DESIGNATION_TOTAL, verify_observations

    key = event["event_id"]
    inputs = context["package"]["event_inputs"]
    packet = inputs[key]
    draw_output = os.environ.get("SPORTS_RESEARCH_DRAW_OUTPUT")
    require(draw_output, "NFL_AVAILABILITY_ARCHIVE_REQUIRED")
    archive = Path(draw_output).parent
    requested = forecast_kwargs.get("model_id")
    bound, trace = bind_weekly_report(packet["official_game_status"], adapter._path().parent, archive,
                                      event, packet, context["cutoff"], requested)
    # Preserve the source package and delegate model selection, inference and draw persistence.
    package = dict(context["package"], event_inputs={**inputs, key: dict(packet, context=bound)})
    row = adapter.forecast_event(event, dict(context, package=package), simulations, **forecast_kwargs)
    result = row["diagnostics"]
    require(row["model_id"] == result["model_id"] and requested in (None, row["model_id"]), "NFL_SELECTED_MODEL_IDENTITY_CONFLICT")
    trace["model_id"] = row["model_id"]
    verify_observations(dict(event, model_id=row["model_id"]), trace, archive)
    if result["selected_arm"] == "combined":
        trace["total_procedure_id"] = DESIGNATION_TOTAL
        trace["native_run_id"] = result["identity"]
        trace["runtime_context"] = retain(archive, json.dumps(bound, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
    names = context["model"]["arms"][result["selected_arm"]]["feature_names"]
    trace["fit_sha256"] = result["model_artifact_sha256"]
    trace["feature_vector_sha256"] = digest({name: result["features"][name] for name in names})
    return dict(row, availability_execution=trace)


def forecast_with_designations(adapter, event, context, simulations=100000, *, semantics="legacy.v1", **forecast_kwargs):
    """Run the pinned identity procedure, with report binding on its native parent when available."""
    from functools import partial
    from types import SimpleNamespace
    from pipelines.cards.semantic_identity import forecast_with_identity

    parent = adapter
    if forecast_kwargs.get("mode", "research_pregame") == "research_pregame":
        packet = context.get("package", {}).get("event_inputs", {}).get(event["event_id"], {})
        if packet.get("official_game_status"):
            parent = SimpleNamespace(__name__=adapter.__name__, forecast_event=partial(forecast_with_report, adapter))
    return forecast_with_identity(parent, event, context, simulations, semantics=semantics, **forecast_kwargs)


def retain(root, blob):
    digest = hashlib.sha256(blob).hexdigest()
    relative = "availability/" + digest
    path = root / relative
    path.parent.mkdir(exist_ok=True, parents=True)
    try:
        with path.open("xb") as out:
            out.write(blob)
    except FileExistsError:
        require(path.read_bytes() == blob, "NFL_RETAINED_SOURCE_CONFLICT")
    return {"path": relative, "sha256": digest}


def attach_capture(package, event, capture_dir, output_dir):
    """Bind the successful HTTP capture to the immutable native event package."""
    from scripts.card_admission import bound_file
    descriptor = json.loads((capture_dir / "manifest.json").read_bytes())
    files = {key: retain(output_dir, bound_file(capture_dir, descriptor[key])) for key in ("source", "receipt")}
    receipt = json.loads(bound_file(output_dir, files["receipt"]))
    require(receipt["status"] == 200 and receipt["sha256"] == files["source"]["sha256"]
            and stamp(receipt["fetched_utc"]) <= stamp(package["captured_at_utc"]), "NFL_CAPTURE_BINDING")
    packet = package["event_inputs"][event["event_id"]]
    packet["official_game_status"] = files
    package["source_fetches"].append({"source": receipt["url"], "sha256": receipt["sha256"],
                                      "fetched_at_utc": receipt["fetched_utc"]})

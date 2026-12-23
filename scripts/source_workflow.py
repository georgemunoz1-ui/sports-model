"""Source acquisition and allowlisted fields for the daily research workflow."""
import datetime as dt
import json
from pathlib import Path
from zoneinfo import ZoneInfo
import subprocess
import sys

from scripts import capture_source_schedules as schedules
from scripts import run_source_scan as scanner


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    with path.open("x") as out:
        json.dump(value, out, sort_keys=True, allow_nan=False)


def asa_transport_failure(row):
    """Only retry a failed transport, before the immutable response file exists."""
    error = row.get("error", "")
    return (row.get("league") == "MLS" and row.get("status") == "FAILED" and not row.get("file")
            and (error in {"The read operation timed out", "timed out", "<urlopen error timed out>",
                           "Remote end closed connection without response", "[Errno 104] Connection reset by peer"}
                 or error.startswith(("HTTP Error 502:", "HTTP Error 503:", "HTTP Error 504:"))))


def acquire_schedules(day, root, leagues=None):
    """No price files are passed to the native workers. Keep a separate receipt."""
    date = dt.date.fromisoformat(day)
    directory = root/"schedule"
    directory.mkdir(parents=True, exist_ok=False)
    sources = []
    for league, url in schedules.routes(date).items():
        if leagues and league not in leagues:
            continue
        try:
            source = schedules.capture(directory, date, league, url)
            if asa_transport_failure(source) and not (directory/"MLS.raw").exists():
                retry = schedules.capture(directory, date, league, url)
                retry["previous_attempts"] = [source]
                source = retry
            sources.append(source)
        except (ImportError, ArithmeticError, LookupError) as exc:
            # Slim dashboard workers have no Parquet reader. Operational has it.
            sources.append(dict(league=league, status="FAILED", date_et=day, url=url,
                                error=str(exc)[:150]))
    write(directory/"report.json", dict(schema="research.source_schedules.v1", sources=sources,
          forecast_input=False, parser_sha256=scanner.digest(Path(schedules.__file__))))
    manifest = scanner.inventory(root, day, ["schedule"])
    if not leagues or "MLS" in leagues:
        from scripts import source_mls
        source_mls.acquire(day,root)
        manifest["mls_sprint_sha256"] = scanner.digest(root/"mls-schedule/report.json")
    write(root/"scan.json", manifest)


def check_stage(root, day, stage):
    manifest = read(root/"scan.json")
    checked = scanner.inventory(root, day, [stage])
    actual = checked["stages"][stage]
    if (manifest.get("date_et") != day or manifest.get("action_authority") is not False or
            manifest.get("forecast_input") is not False or actual.get("parser_matches") is not True
            or manifest["stages"][stage] != actual):
        raise ValueError("SOURCE_RECEIPT_MISMATCH_" + stage)
    if stage=="schedule" and manifest.get("mls_sprint_sha256") and (
            manifest["mls_sprint_sha256"] != scanner.digest(root/"mls-schedule/report.json")):
        raise ValueError("MLS_SCAN_BINDING")
    return read(root/stage/"report.json")


def acquire_boards(day, root):
    result = subprocess.run([sys.executable, str(Path(scanner.__file__)), "--date", day,
                             "--output", str(root), "--stages", "books", "specialists"],
                            timeout=1100, check=False)
    if result.returncode not in (0, 2):
        raise ValueError("BOOK_CAPTURE_FAILED")


def verify_boards(day, root):
    """Replay parsed fields from bytes. An adjacent report digest alone is insufficient."""
    from scripts import capture_specialist_boards as specialist, capture_public_book_board as sbr
    date = dt.date.fromisoformat(day)
    for stage in ("books", "specialists"):
        report = check_stage(root, day, stage)
        expected = ({(l,p,m) for l in sbr.LEAGUES for p in ("FG", "1H") for m in sbr.MARKETS
                    if p=="FG" or l in {"CFB","NFL","CBB","NBA","WNBA"}} if stage == "books" else
                    specialist.expected_routes(root/stage,report,date))
        if stage == "specialists" and (report.get("parsers") != specialist.parser_hashes()
                or report.get("schema") != "research.specialist_boards.v2"):
            raise ValueError("SPECIALIST_PARSER_BINDING")
        for r in report["pages"]:
            league = r["league"]
            key = (league,r["period"],r["market"]) if stage=="books" else (league,r["route"])
            if stage=="specialists" and r["provider"] != specialist.publisher(r["route"]):
                raise ValueError("PROVIDER_BINDING")
            if key not in expected:
                raise ValueError("UNEXPECTED_BOARD")
            expected.remove(key)
            if r["status"] == "FAILED":
                continue
            body = (root/stage/r["file"]).read_bytes()
            if r["http"] != 200:
                raise ValueError("BOARD_STATUS")
            if stage == "books":
                url = sbr.url_for(league,r["market"],r["period"],day)
                if r["url"] != url or r["final_url"] != url:
                    raise ValueError("BOOK_ROUTE")
                replay = sbr.parse(body,league,r["market"],r["period"],day,r["retrieved"])
                active = bool(replay["quotes"])
            else:
                context = None
                if r["route"] == "ScoresAndOdds":
                    if r["schedule"]["file"] != f"{league}-ScoresAndOdds-events.html":
                        raise ValueError("CONTEXT_FILE")
                    context = (root/stage/r["schedule"]["file"]).read_bytes()
                replay = specialist.extract(body,r,league,r["route"],date,context)
                active = bool(replay["rows"])
            if any(r[k] != v for k,v in replay.items()) or active != (r["status"] == "PARSED"):
                raise ValueError("BOARD_REPLAY")
        if expected:
            raise ValueError("BOARD_MISSING")


def model_fixtures(games, day, root, *, at=None):
    """Use official venue flags for the existing ridge home-court term after exact matches."""
    from scripts.source_model_enrichment import _official, ALIASES
    at = at or dt.datetime.now(dt.timezone.utc)
    out, traces = [], {}
    by_league = {}
    for g in games:
        league = g["league"].lower()
        clean = {k:g[k] for k in ("id","league","hid","aid","start","neutral")}
        if league not in ("nba","nhl"):
            out.append(clean)
            continue
        trace = traces[g["id"]] = dict(league=league, status="UNMATCHED", checked_at=at.isoformat())
        if league not in by_league:
            audit = {}
            try:
                rows = _official(root,day,league,at,6,audit)
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                rows = []
                audit["reason"] = str(exc)[:140]
            by_league[league] = rows, audit
        rows, audit = by_league[league]
        trace.update(audit)
        teams = [ALIASES.get(g[k],g[k]) for k in ("away","home")]
        matches = [r for r in rows if set(r["teams"]) == set(teams)]
        if matches:
            official = matches[0]
            if (len(matches) != 1 or official["teams"] != teams or not official["scheduled"]
                    or type(official["neutral"]) is not bool or official["neutral"] != g["neutral"]
                    or schedules.clock(official["start_utc"]) != schedules.clock(g["start"])
                    or at >= schedules.clock(g["start"])):
                trace.update(status="SCHEDULE_CONFLICT")
                continue
            clean["neutral"] = official["neutral"]
            trace.update(status="BOUND", provider_id=official["provider_id"], neutral=clean["neutral"],
                         home_court_multiplier=0 if clean["neutral"] else 0.5)
        out.append(clean)
    return out, traces


def inputs_for_review(games, root, fallback, verified):
    import numpy as np
    if len({g["id"] for g in games}) != len(games):
        raise ValueError("DUPLICATE_EVENT")
    for g in games:
        key = g["id"]
        item = dict(league="CFB" if g["league"] in ("FBS","FCS") else g["league"],
                    event_id=key, home=g["home"], away=g["away"], start=g["start"])
        meta = verified.get(key) or fallback.get(key)
        if meta:
            path = root/meta["draws"]
            if not path.resolve().is_relative_to(root.resolve()) or scanner.digest(path) != meta["sha256"]:
                raise ValueError("DRAW_FILE_BINDING")
            if key not in verified:
                identity = {k:g[k] for k in ("id","league","start","neutral","hid","aid")}
                if (meta.get("identity") != identity or meta["draws"] != f"paired/{key}.npz"
                        or read(path.with_suffix(".json")) != meta):
                    raise ValueError("DRAW_EVENT_BINDING")
                history = read(root/"paired"/(g["league"]+".json"))
                if history["sha256"] != meta["history_sha256"]:
                    raise ValueError("HISTORY_BINDING")
                cutoff = history["cutoff"]
            else:
                if meta["draws"] != f"native-scores/{key}.npz":
                    raise ValueError("NATIVE_DRAW_BINDING")
                cutoff = meta["cutoff"]
            if not (schedules.clock(cutoff) <= schedules.clock(meta["created"]) < schedules.clock(g["start"])):
                raise ValueError("FORECAST_CLOCK")
            with np.load(path, allow_pickle=False) as archive:
                scores = np.column_stack([archive["home"],archive["away"]])
            if scores.shape != (meta["n"],2):
                raise ValueError("DRAW_COUNT")
            item.update(scores=scores, forecast_sha256=meta["sha256"],
                        model_id=meta["model"], cutoff=cutoff)
        yield item


def display_quotes(report):
    """One publisher, operator, vintage and observed instant. Keep all other lines in the audit."""
    from collections import defaultdict
    candidates = defaultdict(lambda: defaultdict(list))
    for r in report["rows"]:
        if (r["status"]!="DIAGNOSTIC" or r["conflict"] or r["timing"]!="CAPTURED_BY_CUTOFF"
                or r["period"]!="FG" or (r["league"]=="MLS" and r["market"]=="ML")):
            continue
        key = (r["kind"],r["provider"],r["operator"],r["captured_at"])
        candidates[r["event_id"]][key].append(r)
    selected = {}
    for eid, groups in candidates.items():
        # Prefer retrieval-time quotes, then widest complete set. Never rank by model edge.
        for key, rows in sorted(groups.items(),key=lambda x:(x[0][0]!="PRESTART_RETRIEVAL_ONLY",
                                                             -len(x[1]),x[0])):
            if len({r["market"] for r in rows}) != len(rows):
                continue
            kind, provider, book, captured = key
            vintage = "reported open" if kind=="REPORTED_OPEN" else "observed pregame"
            q = dict(book=f"{book} · {provider} · {vintage}", captured=captured, provider=provider,
                     kind=kind, source_sha256=[r["source_sha256"] for r in rows])
            for r in rows:
                odds = r["american"]
                if r["market"] == "ML":
                    q.update(home_ml=odds["home"],away_ml=odds["away"])
                elif r["market"] == "ATS":
                    q.update(home_line=r["line"],home_ats=odds["home"],away_ats=odds["away"])
                elif r["market"] == "TOTAL":
                    q.update(total=r["line"],over=odds["over"],under=odds["under"])
            selected[eid] = q
            break
    return selected


def compare(day, root, games, fallback, verified, board_roots):
    from scripts.source_market_review import review
    out = {}
    for sample, directory in board_roots.items():
        verify_boards(sample, directory)
        population = [g for g in games if schedules.clock(g["start"]).astimezone(schedules.ET).date().isoformat()==sample]
        if any(schedules.clock(g["start"]).astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()!=day
               for g in population):
            raise ValueError("WRONG_SLATE")
        result = review(directory, list(inputs_for_review(population,root,fallback,verified)))
        result["scan_sha256"] = scanner.digest(directory/"scan.json")
        result["display"] = display_quotes(result)
        out[sample] = result
    return out


def audit(day, root):
    """Read-only full replay of the scheduled comparison from raw pages and retained draws."""
    card = read(root/"card.json")
    if card["day"] != day or card["authority"] is not False:
        raise ValueError("CARD_SCOPE")
    games = read(root/"slate.json")
    report = read(root/"book-comparisons.json")
    fallback = read(root/"fallback.json")
    verified = read(root/"source-native-pairs.json")
    boards = {d:root/("book-scan-"+d) for d in board_dates(day, games)}
    if compare(day,root,games,fallback,verified,boards) != report:
        raise ValueError("REVIEW_REPLAY")
    display = {k:v for r in report.values() for k,v in r["display"].items()}
    if len(games)!=len(card["games"]):
        raise ValueError("SLATE_CENSUS")
    for a,b in zip(games,card["games"]):
        if (any(a[k]!=b[k] for k in ("league","id","start","home","away","neutral","hid","aid"))
                or b["quote"]!=display.get(a["id"],{})):
            raise ValueError("DISPLAY_BINDING")
        meta = verified.get(a["id"]) or fallback.get(a["id"])
        if meta and any(meta[k]!=b["meta"][k] for k in ("model","created","sha256","draws","n")):
            raise ValueError("FORECAST_BINDING")
        if meta:
            from scripts.slate_dashboard import analytics
            import numpy as np
            with np.load(root/meta["draws"], allow_pickle=False) as z:
                expected = analytics(z["home"],z["away"],b["quote"],soccer=a["league"]=="MLS")
            if any(b[k] != expected[k] for k in ("markets","line","total","sweep")):
                raise ValueError("PRICE_OR_SETTLEMENT_DRIFT")
    return {k:r["summary"] for k,r in report.items()}


def board_dates(day,games):
    return sorted({day}|{schedules.clock(g["start"]).astimezone(schedules.ET).date().isoformat() for g in games})


def replay_models(day, root):
    """Rebuild admitted venue inputs and ridge means from original schedules and history."""
    from scripts import slate_draws as draws
    import numpy as np
    checks = read(root/"source-fixtures.json")
    traces = read(root/"source-model-use.json")
    games = read(root/"slate.json")
    fallback = read(root/"fallback.json")
    observed = {x["checked_at"] for x in checks.values()}
    if len(observed)>1:
        raise ValueError("MIXED_CHECK_CLOCK")
    inputs, replay = model_fixtures(games,day,root/"schedule-scan",
                      at=schedules.clock(next(iter(observed))) if observed else None)
    if replay != checks or set(traces)!=set(checks):
        raise ValueError("SOURCE_FIXTURE_REPLAY")
    models, verified = {}, []
    for g in inputs:
        key, league = g["id"], g["league"]
        pre = checks.get(key,{})
        if pre.get("status")!="BOUND" or key not in fallback:
            if key in checks and traces[key]!=pre:
                raise ValueError("FALSE_USE_CLAIM")
            continue
        m = fallback[key]
        if traces[key] != dict(pre,status="SIMULATED",draw_sha256=m["sha256"],
                               model_id=m["model"],created=m["created"]):
            raise ValueError("SOURCE_TRACE_DRIFT")
        if league not in models:
            artifact = read(root/"paired"/(league+".json"))
            accepted = artifact["accepted"]
            if (draws.sha(draws.packed(accepted))!=artifact["sha256"] or accepted["league"]!=league
                    or schedules.clock(pre["checked_at"])>schedules.clock(artifact["cutoff"])):
                raise ValueError("HISTORY_OR_CLOCK_DRIFT")
            h = accepted["history"]
            models[league] = draws.fit(league,[h[k] for k in sorted(h)],set(accepted["teams"]))
        mu, pool, _, _ = models[league](g)
        if (not np.allclose(mu,m["target"],rtol=0,atol=1e-9) or m["identity"] != g
                or scanner.digest(root/m["draws"]) != m["sha256"]):
            raise ValueError("MODEL_INPUT_REPLAY")
        verified.append(key)
    if any(r["status"]=="SIMULATED" and k not in verified for k,r in traces.items()):
        raise ValueError("UNVERIFIED_USE")
    return dict(verified_events=verified, count=len(verified), action_authority=False)


def native_comparisons(day, stages, board_roots):
    """Post-run cross-check of verified native research. Never substitute joint laws for winner heads."""
    import io
    import numpy as np
    from scripts.source_market_review import review
    from scripts.slate_native import stage, clock
    games, scope = [], {}
    from scripts import source_native_laws as laws
    from zoneinfo import ZoneInfo
    for league in ("mlb","wnba","nba","nhl","mls","cfb","cbb","nfl"):
        try:
            receipt, card, load, provenance = stage(stages, day, league)
            rows = {r["event_id"]:r for r in card["forecasts"] if r["forecast_status"]=="FORECAST_GENERATED"}
            if (card.get("card_date", card.get("date"))!=day or len(rows)!=card["forecast_count"] or
                    len(rows)!=sum(r["forecast_status"]=="FORECAST_GENERATED" for r in card["forecasts"]) or
                    len(receipt["verified_event_ids"])!=len(set(receipt["verified_event_ids"]))):
                raise ValueError("NATIVE_CENSUS")
            group, rejected = [], {}
            if league in ("cbb", "nfl"):
                from scripts.source_run_audit import _source_trace
                _, traces = _source_trace(stages/provenance["stage"], receipt, card, load)
            for key in receipt["verified_event_ids"]:
                r = rows[key]
                start = clock(r["start_time_utc"])
                if (clock(card["generated_at_utc"]) >= start or r.get("dose",0)!=0 or
                        r["action_authority"] is not False or r.get("market_input",False) is not False):
                    raise ValueError("NATIVE_SCOPE")
                game = dict(league=league.upper(), event_id=key, home=r["home_team"], away=r["away_team"],
                            start=r["start_time_utc"], model_id=r["model_id"], cutoff=card["as_of_utc"],
                            forecast_sha256=receipt["card_sha256"])
                if league in ("cbb","nfl"):
                    if start.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat() != day:
                        raise ValueError("NATIVE_PACIFIC_SLATE")
                    try:
                        if (key not in traces or not r.get("input_snapshot_hash") or
                                traces[key].get("input_snapshot_hash") != r["input_snapshot_hash"]):
                            raise ValueError("NATIVE_INPUT_TRACE_UNVERIFIED")
                        reader = laws.college if league=="cbb" else laws.quarterback
                        game.update(reader(card,r,load))
                        game["input_snapshot_hash"] = r["input_snapshot_hash"]
                        group.append(game)
                    except (ValueError, KeyError, TypeError, AttributeError, OSError, IndexError) as exc:
                        rejected[key] = str(exc)[:160]
                    continue
                if r["dose"]!=0 or r.get("identity_semantics")!="market_blind_numeric.v2":
                    raise ValueError("NATIVE_SCOPE")
                name = Path(r["simulation"]["draw_directory"]).name
                if name not in {key.replace(":","_"),key.replace(":","_")+".semantic-v2"}:
                    raise ValueError("DRAW_DIRECTORY")
                folder = "card/draws/"+name+"/"
                def array(field):
                    return np.load(io.BytesIO(load(folder+field+".npy")), allow_pickle=False)
                if league=="mls":
                    pair = np.column_stack([array("home_goals"),array("away_goals")])
                    if pair.shape!=(card["simulation_count"],2):
                        raise ValueError("MLS_SCORE_PAIRS")
                    game["scores"] = pair
                else:
                    flags = array("hw" if league=="mlb" else "winner_draws")
                    if (flags.shape!=(card["simulation_count"],) or not np.isin(flags,[0,1]).all()
                            or r["model_winner"] not in (r["home_team"],r["away_team"])):
                        raise ValueError("WINNER_SHAPE")
                    home = r["model_winner"]==r["home_team"]
                    p = float(flags.mean())
                    if abs((p if home else 1-p)-r["sim_p"])>1e-9:
                        raise ValueError("WINNER_REPLAY")
                    game["model_p_home"] = r["model_p"] if home else 1-r["model_p"]
                group.append(game)
            games.extend(group)
            scope[league] = dict(provenance, verified=len(group), rejected=rejected)
        except (KeyError, ValueError, TypeError, OSError, AttributeError, IndexError) as exc:
            scope[league] = dict(held=str(exc)[:160])
    reports = {}
    for sample,path in board_roots.items():
        selected = [g for g in games if schedules.clock(g["start"]).astimezone(schedules.ET).date().isoformat()==sample]
        if selected:
            verify_boards(sample,path)
            reports[sample] = review(path,selected)
    return dict(stages=scope, reports=reports, forecast_input=False, action_authority=False,
                paired_imports="CBB and NFL paired products remain separate. Use two-pass-readback.json for unique offers.")

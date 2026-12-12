"""Recover the December 8 CBB research slate using strictly earlier source vintages."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import numpy as np
import pandas as pd


DAY = date(2026, 12, 8)
ARCHIVE_SHA = "1e2e8d440bde2defe56d974cbca835a0d00f53de917270c6abb471c19cdc1d01"
MANIFEST_SHA = "c9900ecb8bc77f9aab69e56a5a45d8b9139578389de61baa8011af6fb4d57760"
NATIVE = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
CURRENT = "a05ceb141f6c42ff1a96aecb3fb1181d26f00ce8"
VINTAGE_TIME = "2026-12-08T12:48:55+00:00"
PARQUET = {
    2022: "dbb6ca0c799e19b68764626922cc31e9d0b85b39f7d18e2bca7256c9f51a9392",
    2023: "7a5f4cdb759260e4c955507e1db9c0def240ac45a9ec42d34d96f3e98c48e2c9",
    2024: "2add753178e2a4ccbcd525ed9caf86fca42dbbcbae059192e344184365a564e8",
    2025: "a93af86e371abf74a66ae9040d4c96a000a637a934c369da0b6a03c246ec037d",
    2026: "480896940f9502e537513386efa1ece6ed9cac0bcd8bd30f3493aa6254912aec",
    2027: "778dd8e65757c9a92a72a46e7b9849893818b6b1ccf92edab163d1481750930b",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def historical_games(native, directory, cutoff, recent, recent_sources, *, current=CURRENT, current_sha=PARQUET[2027], latest_day="2026-12-07"):
    """Reconstruct the native final-game input from pinned public season files."""
    directory.mkdir()
    history = {}
    sources = []
    pins = {**PARQUET, 2027: current_sha}
    for year, expected in pins.items():
        commit = current if year == 2027 else native.REFERENCE_COMMIT
        filename = f"mbb_schedule_{year}.parquet"
        url = f"https://raw.githubusercontent.com/{native.HISTORY_REPO}/{commit}/mbb/schedules/parquet/{filename}"
        path = directory / filename
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                        "--retry", "3", "--max-time", "90", "--output", str(path), url], check=True)
        if digest(path) != expected:
            raise ValueError(f"HISTORY_BYTES_CHANGED:{year}")
        sources.append(dict(url=url, commit=commit, sha256=expected, file="history/" + filename,
                            retrieved_at_utc=datetime.now(timezone.utc).isoformat()))
        data = pd.read_parquet(path, columns=["game_id", "season", "season_type", "date", "neutral_site",
                                             "home_id", "away_id", "home_conference_id", "away_conference_id",
                                             "home_score", "away_score", "status_type_name", "status_type_completed"])
        finals = data[
            (data.season == year) & data.season_type.isin([2, 3]) &
            (data.status_type_name == "STATUS_FINAL") & data.status_type_completed &
            data.home_conference_id.isin(native.D1) & data.away_conference_id.isin(native.D1)
        ]
        for game in finals.itertuples(index=False):
            start = native.ts(game.date)
            local_day = start.astimezone(native.PACIFIC).date()
            if start >= cutoff or local_day >= DAY:
                continue
            row = dict(id=str(game.game_id), day=local_day.isoformat(), utc=start.isoformat(),
                       season=year, h=str(game.home_id), a=str(game.away_id),
                       hs=int(game.home_score), **{"as": int(game.away_score)}, neutral=bool(game.neutral_site))
            if row["h"] == row["a"] or min(row["hs"], row["as"]) <= 0 or row["hs"] == row["as"] or row["id"] in history:
                raise ValueError("INVALID_HISTORY:" + row["id"])
            history[row["id"]] = row
    observed = []
    for game in recent.values():
        if (not game["final"] or not game["d1"] or game["type"] not in (2, 3)
                or game["day"] >= DAY.isoformat() or native.ts(game["utc"]) >= cutoff):
            continue
        row = {k: game[k] for k in ("id", "day", "utc", "season", "h", "a", "hs", "as", "neutral")}
        row.update(hs=int(game["hs"]), **{"as": int(game["as"])})
        if min(row["hs"], row["as"]) <= 0 or row["hs"] == row["as"] or row["h"] == row["a"]:
            raise ValueError("INVALID_ARCHIVED_FINAL:" + row["id"])
        prior = history.get(row["id"])
        if prior is not None and any(prior[k] != row[k] for k in ("h", "a", "hs", "as", "neutral")):
            raise ValueError("CONFLICTING_HISTORICAL_FINAL:" + row["id"])
        history[row["id"]] = row
        observed.append({"event_id": row["id"], "date": row["day"], "matched_in_parquet": prior is not None})
    sources.extend(recent_sources)
    games = sorted(history.values(), key=lambda r: (r["day"], r["utc"], r["id"]))
    if not games or games[-1]["day"] != latest_day or set(g["season"] for g in games) != set(PARQUET):
        raise ValueError("INCOMPLETE_HISTORY_WATERMARK")
    return games, sources, observed


def projected_row(native, game, state, prior, bank, state_hash, cfg_hash, out):
    snapshot = {key: game[key] for key in ("id", "h", "a", "hn", "an", "utc", "neutral", "d1")}
    snapshot.update(home_state=state[game["h"]].tolist(), away_state=state[game["a"]].tolist(), state_sha256=state_hash)
    input_hash = native.digest(snapshot)
    home, away = native.project(state, game, prior)
    scores = native.legal_scores(home, away, bank)
    seed = int(native.digest([native.MODEL, cfg_hash, game["id"], input_hash, native.N])[:16], 16)
    rng = np.random.Generator(np.random.PCG64(seed))
    pairs = scores[rng.choice(len(scores), native.N)].astype("<i4")
    file = out / (game["id"] + ".npz")
    np.savez_compressed(file, home=pairs[:, 0], away=pairs[:, 1])
    with np.load(file, allow_pickle=False) as archive:
        if not np.array_equal(np.column_stack([archive["home"], archive["away"]]), pairs):
            raise ValueError("DRAW_READBACK_FAILED")
    return dict(forecast_status="RETROSPECTIVE_FORECAST", model=native.MODEL, model_id=native.MODEL,
                model_state_config_hash=cfg_hash, input_snapshot_hash=input_hash, model_input_snapshot=snapshot,
                projected_home_score=home, projected_away_score=away, home_margin=home-away, total=home+away,
                p_home_win=float(np.mean(scores[:, 0] > scores[:, 1])), p_home_win_sim=float(np.mean(pairs[:, 0] > pairs[:, 1])),
                distributions={"margin": native.pmf(scores[:, 0]-scores[:, 1]), "total": native.pmf(scores.sum(axis=1))},
                distribution_input_sha256=native.sha(scores.astype("<i4").tobytes()), settlement=native.SETTLEMENT,
                simulation=dict(file=file.name, n=native.N, rng="numpy.PCG64", seed=seed,
                                packed_pair_sha256=native.sha(pairs.tobytes()), sha256=digest(file)))


def fitted(native, games):
    state, prior, bank, _, latest_season = native.fit(games)
    if latest_season != 2027:
        raise ValueError("WRONG_REPLAY_SEASON")
    state_hash = native.digest({k: v.tolist() for k,v in sorted(state.items())})
    cfg = dict(model_id=native.MODEL, parameters=native.PARAMS, priors=prior,
               historical_inputs_sha256=native.digest([g for g in games if g["season"] <= 2025]),
               bank_sha256=native.sha(bank.astype("<f8").tobytes()), bank_n=len(bank),
               code_sha256=digest(Path(native.__file__)))
    cfg_hash = native.digest(cfg)
    return state, prior, bank, state_hash, cfg, cfg_hash


def earlier_vintage(native, archive_path, afternoon_proof, afternoon_ncaa_ids, out, rows):
    from scripts import capture_cbb_daily as collector

    archive_hash = "8ef62e30df77907e370a670983b8af20b8b2c3945cdbe8a63d3744acfa776738"
    previous_pin = "735d460fba7aea4b5ebbf585812b6255f3823d3e"
    previous_hash = "af5d55a4cbc85deee5c1a0b4f4a507e20928eda93d20ad916339f953727cb9a9"
    vintage_time = native.ts("2026-12-07T12:33:38+00:00")
    if digest(archive_path) != archive_hash:
        raise ValueError("WRONG_EARLIER_CBB_ARCHIVE")
    with zipfile.ZipFile(archive_path) as archive:
        raw_manifest = archive.read("reconciliation/manifest.json")
        manifest_hash = native.sha(raw_manifest)
        if manifest_hash != "ceb04b69944546fedc77331ce8f8830e25f0c967911d0497026bf1397d610fca":
            raise ValueError("WRONG_EARLY_CBB_MANIFEST")
        manifest = json.loads(raw_manifest)
        cutoff = native.ts(manifest["finished_at_utc"])
        if manifest["date"] != "20261207" or vintage_time >= cutoff:
            raise ValueError("EARLY_CBB_CLOCK")
        sources = {r["url"]: r for r in manifest["sources"]}
        def get(url):
            receipt = sources[url]
            raw = archive.read("reconciliation/" + receipt["file"])
            if (native.sha(raw) != receipt["sha256"] or receipt["file"] != "raw/" + receipt["sha256"] + ".json"
                    or native.ts(receipt["retrieved_at_utc"]) > cutoff):
                raise ValueError("EARLY_CBB_RAW_SOURCE")
            return raw, receipt

        # The adjacent-date archives contain the entire target slate in BOTH feeds.
        recent = {}
        used_sources = []
        entries = {}
        standings, membership_source = get(f"{collector.STANDINGS}?season=2027&level=3")
        standings = json.loads(standings)
        members = {s["team"]["id"] for g in standings["children"] for s in g["standings"]["entries"]}
        if standings["season"]["year"] != 2027 or len(members) < 300:
            raise ValueError("EARLY_CBB_DIVISION_MEMBERSHIP")
        used_sources.append(membership_source)
        for key in ("20261206", "20261207", "20261208"):
            url = f"{collector.ESPN}scoreboard?dates={key}&limit=1000&groups=50"
            raw, receipt = get(url)
            used_sources.append(receipt)
            for event in json.loads(raw)["events"]:
                game = native.normalized(event)
                if game["id"] in recent and recent[game["id"]] != game:
                    raise ValueError("EARLY_CBB_EVENT_CONFLICT")
                recent[game["id"]] = game
                if game["day"] == DAY.isoformat():
                    entries[game["id"]] = (collector.normalize(event, members), event, receipt)
        raw, ncaa_receipt = get(collector.ncaa_url(DAY))
        used_sources.append(ncaa_receipt)
        contests = collector.ncaa_events(raw)
        ncaa = {c["contestId"]: (c,ncaa_receipt) for c in contests
                if datetime.fromtimestamp(c["startTimeEpoch"], native.PACIFIC).date() == DAY}
        # Later data are used only to audit the independent earlier event census.
        # No later schedule, final or odds enter the earlier numerical state.
        if set("CBB:" + k for k in entries) != set(afternoon_proof["records"]) or set(ncaa) != afternoon_ncaa_ids:
            raise ValueError("EARLY_CBB_CENSUS_CHANGED")
        matches, claims = collector.candidate_claims(entries, ncaa)
        records = {}
        for key, (_, event, receipt) in entries.items():
            ids = matches[key]
            official = (None,None)
            if len(ids) == 1 and claims[ids[0]] == 1 and collector.match_ncaa(event, ncaa[ids[0]][0]):
                official = ncaa[ids[0]]
            rec = collector.reconcile_event(event, receipt, *official)
            rec["candidate_contest_ids"] = ids
            records[rec["event_id"]] = rec
        evidence = dict(records=records, sources=sources, manifest_sha256=manifest_hash,
                        coverage_sha256=native.digest(records))
    early_dir = out / "early"
    early_dir.mkdir()
    # Dec 7 games in progress at 02:03Z are explicitly excluded, even if the
    # afternoon archive later recorded finals. The older parquet predates them.
    last_day = max(g["day"] for g in recent.values() if g["final"] and g["d1"] and g["day"] < DAY.isoformat())
    games, origins, observed = historical_games(native, early_dir / "history", cutoff, recent,
        [{"archive_id": 16126521408, **r} for r in used_sources], current=previous_pin,
        current_sha=previous_hash, latest_day=last_day)
    state, prior, bank, state_hash, cfg, cfg_hash = fitted(native, games)
    recovered = []
    for row in rows:
        key = row["event_id"].split(":",1)[1]
        game = recent[key]
        event = entries[key][0]
        if (row["forecast_status"] != "UNAVAILABLE" or not row["both_d1"] or not event["both_d1"]
                or not game["d1"] or game["type"] not in (2,3) or game["status"] != "STATUS_SCHEDULED"):
            continue
        # Coverage policy is fixed by timing. The later stage's unresolved-team
        # rows cannot be admitted via this earlier timing recovery.
        if native.ts(row["start_time_utc"]) > native.ts("2026-12-08T23:37:53.782562Z"):
            continue
        hold, timing = native.target_gate(game, evidence, cutoff)
        if hold or min(state[game["h"]][2],state[game["a"]][2]) < native.PARAMS["min_prior_games"]:
            continue
        row["afternoon_disposition"] = row.pop("reason")
        row.update(projected_row(native, game, state, prior, bank, state_hash, cfg_hash, out))
        row.update(schedule_reconciliation=timing, source_artifact_id=16126521408,
                   replay_input_id="CBB_DEC07_EVENING_ADJACENT_SLATE_ARCHIVE",
                   source_status=game["status"], historical_information_cutoff_utc=cutoff.isoformat(),
                   input_scope="December 7 evening lookahead; pre-cutoff history only, no matched price")
        recovered.append(row["event_id"])
    # Pricing is an independent read of the bound event, after forecast generation.
    for row in rows:
        if row["event_id"] not in recovered:
            continue
        item, raw_event, receipt = entries[row["event_id"].split(":",1)[1]]
        try:
            if native.ts(receipt["retrieved_at_utc"]) > cutoff or native.ts(receipt["retrieved_at_utc"]) >= native.ts(row["schedule_reconciliation"]["pregame_cutoff_utc"]):
                raise ValueError("EARLY_QUOTE_CLOCK")
            offers = raw_event["competitions"][0].get("odds", [])
            for offer in offers:
                for side in ("away","home"):
                    if str(offer[side+"TeamOdds"]["team"]["id"]) != item[side+"_id"]:
                        raise ValueError("EARLY_QUOTE_TEAM_IDENTITY")
            quote = collector.quote({**item,"pregame_cutoff_utc":row["schedule_reconciliation"]["pregame_cutoff_utc"]},
                                    {"header":raw_event,"pickcenter":offers}, receipt)
            if quote["quote_status"] == "CAPTURED_PRETIP":
                quote.update(source_artifact_id=16126521408, timestamp_basis="ESPN archived scoreboard competition.odds side.close; no provider tick")
                row["quote"] = quote
                row["input_scope"] = "December 7 evening lookahead with a separately captured pretip quote from the same archive"
            else:
                row["quote_disposition"] = quote["quote_status"]
        except (KeyError,TypeError,ValueError) as exc:
            row["quote_disposition"] = "UNAVAILABLE:" + str(exc)
    return dict(source_run=47967227499, source_artifact=16126521408, source_archive_sha256=archive_hash,
                historical_information_cutoff_utc=cutoff.isoformat(), source_manifest_sha256=manifest_hash,
                recovered_event_ids=recovered, current_history_commit=previous_pin,
                current_history_commit_timestamp_utc=vintage_time.isoformat(), native_model_config=cfg,
                state_sha256=state_hash, history_sha256=native.digest(games),
                history_counts=Counter(g["season"] for g in games), supplemental_finals=observed,
                source_vintages=origins, absent_standalone_scoreboards=["2026-12-04","2026-12-05","2026-12-09"],
                espn_target_count=len(entries), ncaa_target_count=len(ncaa))


def checked_preview(path):
    from html.parser import HTMLParser

    class Articles(HTMLParser):
        def __init__(self):
            super().__init__()
            self.capturing = False
            self.articles = []

        def handle_starttag(self, tag, attrs):
            if tag == "script":
                self.capturing = dict(attrs).get("type") == "application/ld+json"

        def handle_data(self, data):
            if self.capturing:
                payload = json.loads(data)
                if isinstance(payload, dict) and payload.get("@type") == "NewsArticle":
                    self.articles.append(payload)

        def handle_endtag(self, tag):
            if tag == "script":
                self.capturing = False

    parser = Articles()
    parser.feed(path.read_text(encoding="utf8"))
    if len(parser.articles) != 1:
        raise ValueError("SCHOOL_ARTICLE_IDENTITY")
    article = parser.articles[0]
    fields = [article["headline"], article["publisher"]["name"], article["datePublished"],
              article["dateModified"], article["description"]]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest(), article["datePublished"]


def reviewed_utrgv(native, recon, original, output):
    from scripts import capture_cbb_daily as collector

    eid = "401925110"
    full_id = "CBB:" + eid
    if original["records"][full_id]["issues"] != ["IDENTITY_NOT_CROSS_CHECKED"]:
        raise ValueError("UTRGV_ORIGINAL_DISPOSITION")
    previews = [
        ("https://goutrgv.com/news/2026/12/7/mens-basketball-mens-basketball-ready-for-rematch-tuesday-at-texas-state.aspx", "a53428b919ebe380f0980102d209a60d76c0ff80a0997680e4f3b624278601d9"),
        ("https://txst.com/news/2026/12/7/mens-basketball-texas-state-to-complete-season-series-with-utrgv-at-strahan-arena.aspx", "064a7d51663532b5acbed9e746621ed5f9853f1018aee11d70eefb29062d29d4"),
    ]
    receipts = []
    for i,(url, expected) in enumerate(previews):
        path = output / f"identity_preview_{i}.html"
        subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "2", "--max-time", "20",
                        "--user-agent", "Mozilla/5.0", "--output", str(path), url], check=True)
        fingerprint, published = checked_preview(path)
        if fingerprint != expected or not published.startswith("2026-12-07T"):
            raise ValueError("SCHOOL_PREVIEW_PUBLICATION_OR_CONTENT_CHANGED")
        # Both Dec 7 newsrooms named the programs, venue and 7 p.m. local tip.
        # Retain a structured receipt; articles are corroboration only at replay.
        receipts.append(dict(url=url, published_local=published, retrieved_at_utc=datetime.now(timezone.utc).isoformat(),
                             raw_sha256=digest(path), reviewed_fields_sha256=fingerprint))
        path.unlink()
    receipts_by_url = original["sources"]
    entries, contests = {}, {}
    for url,receipt in receipts_by_url.items():
        if "/scoreboard?dates=" in url and "basketball" in url:
            for event in read(recon / receipt["file"])["events"]:
                if native.ts(event["date"]).astimezone(native.PACIFIC).date() == DAY:
                    entries[event["id"]] = (collector.normalize(event,set()),event,receipt)
        elif "sdataprod.ncaa.com" in url:
            for ncaa in collector.ncaa_events((recon / receipt["file"]).read_bytes()):
                if datetime.fromtimestamp(ncaa["startTimeEpoch"],native.PACIFIC).date() == DAY:
                    contests[ncaa["contestId"]] = (ncaa,receipt)
    before, _ = collector.candidate_claims(entries,contests)
    if set("CBB:" + k for k in before) != set(original["records"]) or any(
        sorted(v) != sorted(original["records"]["CBB:" + k]["candidate_contest_ids"]) for k,v in before.items()
    ):
        raise ValueError("ORIGINAL_FULL_SLATE_IDENTITY_MISMATCH")
    previous = collector.REVIEWED_NCAA_ALIASES
    if "292" in previous or before[eid]:
        raise ValueError("UTRGV_MAPPING_COLLISION")
    collector.REVIEWED_NCAA_ALIASES = {**previous, "292": ("UTRGV", "utrgv")}
    try:
        after, claims = collector.candidate_claims(entries,contests)
        contest_id = 6655325
        if ([k for k in before if before[k] != after[k]] != [eid] or after[eid] != [contest_id]
                or claims[contest_id] != 1):
            raise ValueError("UTRGV_ONE_TO_ONE_ONLY")
        item,event,espn = entries[eid]
        if (item["home_id"],item["away_id"],item["neutral_site"],native.ts(item["start_time_utc"]).isoformat()) != (
            "326","292",False,"2026-12-09T01:00:00+00:00"
        ):
            raise ValueError("UTRGV_HOST_OR_TIP_CHANGED")
        record = collector.reconcile_event(event,espn,*contests[contest_id])
        if record["issues"] or record["ncaa_orientation"] != "DIRECT" or record["tip_policy"] != "EXACT":
            raise ValueError("UTRGV_RECONCILIATION_FAILED")
    finally:
        collector.REVIEWED_NCAA_ALIASES = previous
    records = {**original["records"], full_id: record}
    revised = {**original,"records": records,"coverage_sha256": native.digest(records)}
    return revised, dict(event_id=full_id, independent_previews=receipts, original_disposition="IDENTITY_NOT_CROSS_CHECKED",
                         decision="RETROSPECTIVE_IDENTITY_CORRECTION", mapping={"espn_team_id":"292", "ncaa_name":"UTRGV",
                         "ncaa_slug":"utrgv"}, original_coverage_sha256=original["coverage_sha256"],
                         corrected_coverage_sha256=revised["coverage_sha256"], changed_claims=1, unchanged_siblings=len(before)-1)


def produce(native, recon, out, early_archive):
    capture = read(recon / "manifest.json")
    cutoff = native.ts(capture["finished_at_utc"])
    if native.ts(VINTAGE_TIME) >= cutoff:
        raise ValueError("HISTORY_VERSION_AFTER_CUTOFF")
    proof = native.load_evidence(recon, MANIFEST_SHA, DAY, cutoff)
    recent = {}
    recent_sources = []
    for key in ("20261207", "20261208", "20261209"):
        url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard?dates={key}&limit=1000&groups=50"
        receipt = proof["sources"][url]
        recent_sources.append({"archive_id": 16231185228, **receipt})
        for event in read(recon / receipt["file"])["events"]:
            game = native.normalized(event)
            if game["id"] in recent and game != recent[game["id"]]:
                raise ValueError("CONFLICTING_ARCHIVED_SCOREBOARD_EVENT")
            recent[game["id"]] = game
    targets = [x for x in recent.values() if x["day"] == DAY.isoformat()]
    slate = {x["event_id"]: x for x in read(recon / "schedule-20261208.json")["events"]}
    if {"CBB:" + x["id"] for x in targets} != set(slate) or len(targets) != len(slate) or set(slate) != set(proof["records"]):
        raise ValueError("CBB_SCHEDULE_CENSUS_DISAGREEMENT")
    games, sources, recent_history = historical_games(native, out / "history", cutoff, recent, recent_sources)
    state, prior, bank, state_hash, cfg, cfg_hash = fitted(native, games)
    identity_proof = proof
    try:
        identity_proof, identity_decision = reviewed_utrgv(native, recon, proof, out)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        identity_decision = dict(event_id="CBB:401925110", decision="IDENTITY_REVIEW_HELD", reason=str(error))
    rows = []
    for game in sorted(targets, key=lambda x: (x["utc"], x["id"])):
        eid = "CBB:" + game["id"]
        event = slate[eid]
        row = dict(event_id=eid, home_team=game["hn"], away_team=game["an"], start_time_utc=game["utc"],
                   forecast_status="UNAVAILABLE", both_d1=event["both_d1"], source_status=game["status"],
                   canonical_registration=False, action_authority=False)
        rows.append(row)
        if not event["both_d1"] or not game["d1"] or game["type"] not in (2,3):
            row["reason"] = "OUTSIDE_VERIFIED_D1_PAIR"
            continue
        gate_proof = identity_proof if eid == "CBB:401925110" else proof
        hold, timing = native.target_gate(game, gate_proof, cutoff)
        if hold or game["status"] != "STATUS_SCHEDULED" or native.ts(game["utc"]) <= cutoff:
            row["reason"] = hold or "ALREADY_STARTED_AT_ARCHIVED_CAPTURE"
            continue
        if min(state[game["h"]][2], state[game["a"]][2]) < native.PARAMS["min_prior_games"]:
            row["reason"] = "INSUFFICIENT_TEAM_HISTORY"
            continue
        row.update(projected_row(native, game, state, prior, bank, state_hash, cfg_hash, out))
        row.update(schedule_reconciliation=timing, source_artifact_id=16231185228,
                   replay_input_id="CBB_DEC08_AFTERNOON_ARCHIVE", input_scope="December 8 afternoon captured slate and prior-day history",
                   historical_information_cutoff_utc=cutoff.isoformat())

        if eid == "CBB:401925110" and identity_decision["decision"] == "RETROSPECTIVE_IDENTITY_CORRECTION":
            row.update(original_disposition="IDENTITY_NOT_CROSS_CHECKED", replay_input_id="CBB_DEC08_REVIEWED_UTRGV_IDENTITY",
                       identity_correction=identity_decision)

    # Attach only original, time-bound quote fields after all forecasts are finished.
    quotes = {x["event_id"]: x for x in read(recon / "quotes-20261208.json")["quotes"]}
    for row in rows:
        quote = quotes.get(row["event_id"])
        if not quote or quote["quote_status"] != "CAPTURED_PRETIP" or row["forecast_status"] != "RETROSPECTIVE_FORECAST":
            continue
        receipt = proof["sources"][quote["source_url"]]
        if (quote["source_sha256"] != receipt["sha256"] or quote["quote_retrieved_at_utc"] != receipt["retrieved_at_utc"]
                or quote["source_state"] != "STATUS_SCHEDULED" or native.ts(quote["quote_retrieved_at_utc"]) > cutoff
                or native.ts(quote["quote_retrieved_at_utc"]) >= native.ts(row["schedule_reconciliation"]["pregame_cutoff_utc"])):
            raise ValueError("UNBOUND_ARCHIVED_QUOTE:" + row["event_id"])
        row["quote"] = quote

    afternoon_coverage = read(recon / "coverage.json")
    all_ncaa = {r["ncaa_contest_id"] for r in afternoon_coverage["events"] if r["ncaa_contest_id"] is not None}
    all_ncaa.update(r["contestId"] for r in afternoon_coverage["unmatched_ncaa"])
    earlier = earlier_vintage(native, early_archive, proof, all_ncaa, out, rows) if early_archive else None
    output = dict(identity_review=identity_decision, earlier_vintage=earlier, schema="sports.cbb.reconstructed_card.v1", date=DAY.isoformat(), league="cbb",
                  classification="RETROSPECTIVE_RECONSTRUCTION", action_authority=False, market_input=False,
                  production_publication=False, canonical_registration=False, official_units=0,
                  historical_information_cutoff_utc=cutoff.isoformat(), generated_at_utc=datetime.now(timezone.utc).isoformat(),
                  input_scope="Pinned hoopR seasons, verified original two-source slate, and December 7–9 ESPN scoreboard receipts. December 4–6 standalone scoreboards lack a same-afternoon capture; exact input parity unverified.",
                  recovered_supplemental_scoreboard_dates=["2026-12-07","2026-12-08","2026-12-09"],
                  unrecovered_same_afternoon_scoreboard_dates=["2026-12-04","2026-12-05","2026-12-06"],
                  archived_supplemental_finals_consumed=recent_history,
                  original_run_id=48187922976, original_artifact_id=16231185228, original_artifact_sha256=ARCHIVE_SHA,
                  reconciliation_manifest_sha256=MANIFEST_SHA, source_code_sha=NATIVE, recovery_code_sha=os.environ.get("GITHUB_SHA"),
                  recovery_run_id=os.environ["GITHUB_RUN_ID"], current_history_version_timestamp_utc=VINTAGE_TIME,
                  history_sources=sources, history_sha256=native.digest(games), model=cfg, state_sha256=state_hash,
                  history_finals_by_season=Counter(g["season"] for g in games), latest_history_start_utc=games[-1]["utc"],
                  forecast_counts=Counter(r["forecast_status"] for r in rows), forecasts=rows)
    native.write(out / "card.json",output)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--native", type=Path, required=True)
    ap.add_argument("--evidence", type=Path, required=True)
    ap.add_argument("--early-evidence", type=Path)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise ValueError("HOSTED_RESEARCH_EXECUTION_REQUIRED")
    if digest(args.evidence) != ARCHIVE_SHA:
        raise ValueError("WRONG_DEC8_SOURCE_ARCHIVE")
    root = args.native.resolve()
    if git(root, "rev-parse", "HEAD") != NATIVE or git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("NATIVE_SOURCE_PIN")
    with tempfile.TemporaryDirectory() as tmp:
        extract = Path(tmp)
        with zipfile.ZipFile(args.evidence) as archive:
            archive.extractall(extract)
        # The original daily collector applied only this patch to the pinned tree.
        patch = extract / "cbb_reviewed_identity.patch"
        git(root, "apply", str(patch))
        try:
            if git(root, "diff", "--name-only").splitlines() != ["scripts/capture_cbb_daily.py"]:
                raise ValueError("COLLECTOR_PATCH_SCOPE")
            sys.path.insert(0, str(root))
            from scripts import cbb_shadow as native
            args.output.mkdir(parents=True, exist_ok=False)
            produce(native, extract / "reconciliation", args.output, args.early_evidence)
        finally:
            git(root, "apply", "--reverse", str(patch))


if __name__ == "__main__":
    main()

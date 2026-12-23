"""Read-only market comparisons against already frozen forecasts.

The coordinator verifies scan manifests and the native forecast/draw bindings.
Only two-sided (three-way for MLS ML) full-game offers can receive model gaps.
A price seen later than the forecast is explicitly retrospective. No source
here attests a closing price or a trade, even when two providers agree.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import unicodedata
from zoneinfo import ZoneInfo

import numpy as np


def _key(s):
    if not isinstance(s, str):
        return ""
    return _normalized(s)


@lru_cache(maxsize=8192)
def _normalized(s):
    text = unicodedata.normalize("NFKD", s.casefold().replace("&", "and"))
    return re.sub("[^a-z0-9]", "", text)


def _aliases(*groups):
    return {_key(alias): _key(group[0]) for group in groups for alias in group}


# Never match shared prefixes, team city alone, nicknames by substring, or fuzzy ranks.
_COLLEGE = _aliases(
    ("Arizona State Sun Devils", "Arizona ST Sun Devils", "Arizona State", "Arizona St"),
    ("Washington Huskies", "Washington"),
    ("Miami OH RedHawks", "Miami OH", "Miami Ohio"),
    ("Delaware Fightin' Blue Hens", "Delaware Blue Hens", "Delaware"),
    ("Georgia Southern Eagles", "Georgia Southern"),
    ("Toledo Rockets", "Toledo"),
)
_ALIASES = {
    "CFB": {**_COLLEGE, **_aliases(
        ("Wyoming Cowboys","Wyoming"), ("Tulane Green Wave","Tulane"),
        ("San Diego State Aztecs","San Diego State"), ("UNLV Rebels","UNLV"),
    )}, "CBB": {**_COLLEGE, **_aliases(
        # Full CBB names only. SportsLine must still supply its team objects on
        # the same page, in the same orientation, at the exact scheduled UTC.
        ("UConn Huskies","Connecticut Huskies"),
        ("NJIT Highlanders","New Jersey Tech Highlanders"),
        ("Mississippi Rebels","Ole Miss Rebels"),
        ("American Eagles","American University Eagles"),
        ("Penn Quakers","Pennsylvania Quakers"),
        ("LIU Sharks","Long Island University Sharks"),
        ("FDU Knights","Fairleigh Dickinson Knights"),
        ("Utah Runnin' Utes","Utah Utes"),
        ("Southeastern Louisiana Lions","SE Louisiana Lions"),
        ("California Riverside Highlanders","UC Riverside Highlanders"),
    )},
    "MLS": _aliases(("Vancouver Whitecaps", "Vancouver Whitecaps FC"),
                    ("Chicago Fire FC", "Chicago Fire"), ("Houston Dynamo FC","Houston Dynamo"),
                    ("Los Angeles Galaxy","LA Galaxy"), ("Los Angeles FC","LAFC"),
                    ("Seattle Sounders FC","Seattle Sounders"), ("Saint Louis City SC","St Louis CITY SC")),
    "NBA": _aliases(("Los Angeles Clippers", "LA Clippers"), ("Los Angeles Lakers", "LA Lakers")),
    "NHL": _aliases(("Los Angeles Kings", "LA Kings"), ("St Louis Blues", "Saint Louis Blues")),
    "NFL": _aliases(("Los Angeles Rams", "LA Rams"), ("Los Angeles Chargers", "LA Chargers")),
}
_MARKETS = {"moneyline": "ML", "spread": "ATS", "total": "TOTAL"}
_PRESTART = {"SBR": "6", "SportsLine": "SCHEDULED", "VegasInsider": "https://schema.org/EventScheduled",
             "BettingPros": "scheduled", "ScoresAndOdds": "https://schema.org/EventScheduled"}
_ET = ZoneInfo("America/New_York")


def same_team(league: str, left: str, right: str) -> bool:
    """Conservative, league-scoped equality. Empty or numeric IDs are not team names."""
    a, b = _key(left), _key(right)
    table = _ALIASES.get(league.upper(), {})
    return bool(a and b and not a.isdigit() and table.get(a, a) == table.get(b, b))


def _clock(value):
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return t.astimezone(timezone.utc) if t.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _operator(name):
    return {"mgm": "betmgm", "hardrockbet": "hardrock"}.get(_key(name), _key(name))


def _names(raw, provider, league):
    """Resolve display names from the *same* provider response as the quote."""
    names = defaultdict(set)
    if provider == "SportsLine":
        text = raw.decode().replace('\\"', '"')
        expected = {"CBB": "NCAAB", "CFB": "NCAAF"}.get(league, league)
        for hit in re.finditer(r'\{"__typename":"CompetitionDTOTeam"', text):
            team, _ = json.JSONDecoder().raw_decode(text, hit.start())
            if team.get("league") != expected or team.get("deleted"):
                continue
            loc, nick = team.get("location"), team.get("nickName")
            if loc and nick:
                key = str(team["id"])
                names[key].add(f"{loc} {nick}")
                if league in ("CBB", "CFB"):
                    names[key].add(loc)
                if team.get("abbr"):
                    names[key].add(team["abbr"])
    elif provider == "SBR":
        scripts = re.findall(rb'<script\b[^>]*\bid="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
        if len(scripts) == 1:
            for tab in json.loads(scripts[0])["props"]["pageProps"]["oddsTables"]:
                for game in tab["oddsTableModel"]["gameRows"]:
                    for side in ("homeTeam", "awayTeam"):
                        team = game["gameView"][side]
                        key = team.get("fullName")
                        if key:
                            names[key].add(key)
                            if team.get("shortName"):
                                names[key].add(team["shortName"])
                            if league in ("CBB", "CFB") and team.get("name"):
                                names[key].add(team["name"])
    # Ambiguous shorthand on the same slate cannot identify a team.
    owners = defaultdict(set)
    for key, values in names.items():
        for value in values:
            owners[_key(value)].add(key)
    return {k: sorted(v for v in values if len(owners[_key(v)]) == 1) for k, values in names.items()}


def _pages(root, holds):
    for stage in ("books", "specialists"):
        folder = root/stage
        if not (folder/"report.json").is_file():
            holds[f"MISSING_{stage.upper()}"] += 1
            continue
        report = json.loads((folder/"report.json").read_bytes())
        for page in report["pages"]:
            if page["status"] != "PARSED":
                holds[page["league"] + "_" + page["status"]] += 1
                continue
            provider = "SBR" if stage == "books" else page["provider"]
            path = folder/page["file"]
            if path.resolve().parent != folder.resolve() or not path.is_file():
                raise ValueError("UNBOUND_SOURCE_PATH")
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != page["sha256"]:
                raise ValueError("SOURCE_HASH_MISMATCH")
            names = _names(raw, provider, page["league"])
            for q in page["quotes" if stage == "books" else "rows"]:
                yield provider, page, names, q


def _match(games, provider, page, names, q):
    league = page["league"]
    side_names = {}
    for s in ("home", "away"):
        if provider == "SportsLine":
            side_names[s] = names.get(str(q[s+"_id"]), [])
        else:
            side_names[s] = names.get(q[s], [q[s]])
    if not all(side_names.values()):
        return None, "PROVIDER_TEAM_ID_UNRESOLVED"
    matches = [i for i, g in enumerate(games) if g["league"] == league and
               all(any(same_team(league, g[s], name) for name in side_names[s]) for s in side_names)]
    if not matches:
        if any(g["league"] == league and
               all(any(same_team(league, g[other], name) for name in side_names[s])
                   for s,other in (("home","away"),("away","home"))) for g in games):
            return None, "REVERSED_ORIENTATION"
        return None, "TEAM_PAIR_UNRESOLVED"
    when = _clock(q.get("scheduled_start", q.get("start")))
    if provider == "VSiN":
        # A calendar day and display clock never substitute for a certified instant.
        matches = [i for i in matches if _clock(games[i]["start"]) and
                   _clock(games[i]["start"]).astimezone(_ET).strftime("%Y%m%d") == str(q["event_id"])[:8]]
    else:
        matches = [i for i in matches if when and _clock(games[i]["start"]) == when]
    if len(matches) != 1:
        return None, "AMBIGUOUS_GAME" if matches else "START_UNRESOLVED"
    return matches[0], None


def _odds(league, market, line, american):
    expected = {"over", "under"} if market == "TOTAL" else {"home", "away"}
    if market == "ML" and league == "MLS":
        expected.add("draw")
    if set(american) != expected or any(type(x) is not int or abs(x) < 100 for x in american.values()):
        raise ValueError("INCOMPLETE_PRICE_SET")
    if market == "ML":
        if line is not None:
            raise ValueError("UNEXPECTED_LINE")
    elif market not in ("ATS", "TOTAL") or type(line) not in (int, float) or not math.isfinite(line):
        raise ValueError("INVALID_MARKET_OR_LINE")
    elif (market == "TOTAL" and line <= 0) or (line * 2) % 1:
        raise ValueError("UNSUPPORTED_LINE")
    raw = {k: (100/(x+100) if x > 0 else -x/(100-x)) for k, x in american.items()}
    return {k: v/sum(raw.values()) for k, v in raw.items()}


def _law(game, market, line, scores):
    league = game["league"]
    p = game.get("model_p_home")
    if league == "CBB" and game.get("native_marginals") and market in {"ATS","TOTAL"}:
        from scripts.source_native_laws import settle
        return settle(game["native_marginals"]["total" if market=="TOTAL" else "margin"], market, line)
    if market == "ML" and league == "NFL" and game.get("qb_decisive_only") is True:
        from scripts.source_native_laws import QB, probability
        if game.get("model_id") != QB or not probability(p) or not game.get("native_witness_sha256"):
            raise ValueError("NFL_NATIVE_BINARY")
        return dict(method="NATIVE_QB_NON_TIE", model={"home":p,"away":1-p}, push=None,
                    settlement="TIES_REFUND_CONDITIONAL_PROBABILITY")
    if market == "ML" and league not in ("MLS", "NFL") and p is not None:
        if isinstance(p, (bool, np.bool_)) or not isinstance(p, (int, float, np.number)) or not 0 <= p <= 1:
            raise ValueError("INVALID_WINNER_PROBABILITY")
        return dict(method="NATIVE_WINNER", model={"home": float(p), "away": 1-float(p)}, push=0.0)
    if scores is None:
        raise ValueError("MISSING_DRAW_OR_TIE_LAW" if market == "ML" and league in ("MLS", "NFL")
                         else "NO_RETAINED_MODEL_LAW")
    x, y = scores.T
    first, other = ("over", "under") if market == "TOTAL" else ("home", "away")
    value = x+y-line if market == "TOTAL" else x-y+(line or 0)
    counts = {first: int(np.count_nonzero(value > 0)), other: int(np.count_nonzero(value < 0))}
    pushes = len(scores) - sum(counts.values())
    if market == "ML" and league == "MLS":
        counts["draw"], pushes = pushes, 0
    denominator = len(scores) - pushes
    if not denominator:
        raise ValueError("NO_DECISIVE_DRAWS")
    return dict(method="PAIRED_SCORE_FREQUENCY", counts=counts, n=len(scores), pushes=pushes,
                push=pushes/len(scores), model={k: v/denominator for k, v in counts.items()})


def _scores(g):
    if g.get("scores") is None:
        return None
    s = np.asarray(g["scores"])
    if (s.ndim != 2 or s.shape[1] != 2 or not len(s) or s.dtype.kind not in "iuf" or
            not np.isfinite(s).all() or np.any(s < 0) or np.any(s > 10000) or np.any(s != np.floor(s))):
        raise ValueError("INVALID_PAIRED_SCORES")
    # Cast before subtraction to avoid unsigned integer wraparound.
    s = s.astype(np.int64, copy=False)
    if g["league"] not in ("MLS", "NFL") and np.any(s[:, 0] == s[:, 1]):
        raise ValueError("UNRESOLVED_FINAL_TIES")
    return s


def review(scan_root: Path, games: list[dict]) -> dict:
    """Join preverified reports to immutable model identities without modifying either.

    Prices and model values are probabilities in [0, 1]. Model outcomes at
    pushable lines are conditional on a decisive result, with push mass shown
    separately. NFL ML assumes refunded ties, MLS ML has three outcomes.
    """
    rows, summary, holds, conflicts = [], [], Counter(), []
    scores, score_errors, cache = {}, {}, {}
    for i, g in enumerate(games):
        summary.append({k: g.get(k) for k in ("league", "event_id", "home", "away", "start",
                                              "model_id", "cutoff", "forecast_sha256")})
        summary[-1].update(matched=0, compared=0, held=0, products=[])
        try:
            scores[i] = _scores(g)
        except (TypeError, ValueError) as exc:
            scores[i] = None
            score_errors[i] = str(exc)
    grouped = defaultdict(list)
    display, matches = [], {}
    for provider, page, names, q in _pages(Path(scan_root), holds):
        match_key = (provider, page["sha256"], q.get("provider_event_id", q.get("event_id")),
                     q.get("home", q.get("home_id")), q.get("away", q.get("away_id")),
                     q.get("scheduled_start", q.get("start")))
        if match_key not in matches:
            matches[match_key] = _match(games, provider, page, names, q)
        idx, reason = matches[match_key]
        if idx is None:
            holds[provider + "_" + reason] += 1
            continue
        game = games[idx]
        record = summary[idx]
        record["matched"] += 1
        league = game["league"]
        book = q.get("sportsbook", q.get("book"))
        capture = page.get("retrieved", page.get("retrieved_utc"))
        issued = q.get("timestamp_source", q.get("quote_time"))
        row = dict(league=league, event_id=game["event_id"], provider=provider,
                   provider_event_id=q.get("provider_event_id", q.get("event_id")),
                   operator=_operator(book), sportsbook=book, period=q["period"], kind=q["kind"],
                   source_url=page["url"], source_sha256=page["sha256"], captured_at=capture,
                   price_time=issued, model_id=game.get("model_id"), cutoff=game.get("cutoff"),
                   forecast_sha256=game.get("forecast_sha256"), status="HOLD", conflict=False)
        for field in ("native_law_sha256","native_witness_sha256","input_snapshot_hash"):
            if field in game:
                row[field] = game[field]
        if provider == "ScoresAndOdds":
            row.update(context_sha256=page["schedule"]["sha256"], context_url=page["schedule"]["url"])
        rows.append(row)
        if provider == "VSiN":
            row.update(market="DISPLAY", display=q)
            display.append((idx, row))
            local = _clock(game["start"]).astimezone(_ET).strftime("%I:%M %p").lstrip("0")
            row["reason"] = ("UNDATED_DISPLAY_ONLY" if re.search(r"(?<!\d)0?" + local, q["clock_label"])
                             else "DISPLAY_START_MISMATCH")
            record["held"] += 1
            holds[row["reason"]] += 1
            continue
        market = _MARKETS.get(q["market"], q["market"])
        line = q.get("home_line_or_total") if provider == "SBR" else q["lines"].get(
            "over" if market == "TOTAL" else "home")
        row.update(market=market, line=line, american=q["american"],
                   provider_status=q.get("provider_status", q.get("status")),
                   provider_start=q.get("scheduled_start", q.get("start")))
        try:
            if not book or not row["operator"]:
                raise ValueError("MISSING_BOOK")
            if provider != "SBR" and market != "ML":
                if line is None or (q["lines"].get("under") != line if market == "TOTAL" else
                                    q["lines"].get("away") != -line):
                    raise ValueError("UNPAIRED_LINE")
            row["no_vig"] = _odds(league, market, line, q["american"])
            captured, cutoff, start = map(_clock, (capture, game.get("cutoff"), game["start"]))
            if not captured or (issued is not None and (not _clock(issued) or _clock(issued) > captured)):
                raise ValueError("UNBOUND_PRICE_CLOCK")
            if q.get("side_update_labels"):
                row["side_update_labels"] = q["side_update_labels"]
            if row["kind"] == "PRESTART_RETRIEVAL_ONLY" and _clock(q.get("timestamp_captured")) != captured:
                raise ValueError("CAPTURE_CLOCK_MISMATCH")
            if row["kind"] == "PRESTART_RETRIEVAL_ONLY":
                expected = "not_started" if (league,provider)==("MLS","BettingPros") else _PRESTART.get(provider)
                if captured >= start or expected is None or q.get("provider_status") != expected:
                    raise ValueError("STARTED_OR_UNKNOWN")
            elif row["kind"] != "REPORTED_OPEN":
                raise ValueError("UNSUPPORTED_PRICE_VINTAGE")
            row["timing"] = ("POST_START_RETRIEVAL" if captured >= start else
                             "NO_CUTOFF" if cutoff is None else
                             "AFTER_CUTOFF" if captured > cutoff else "CAPTURED_BY_CUTOFF")
            # Opening claims for one operator are comparable across publishers.
            # Moving prices without the same observation clock are distinct.
            if row["kind"] == "REPORTED_OPEN":
                grouped[idx, row["operator"], row["period"], market].append(row)
            if row["period"] != "FG":
                raise ValueError("NO_PERIOD_LAW")
            if cutoff is None or cutoff >= start:
                raise ValueError("NO_PREGAME_CUTOFF")
            if not game.get("model_id") or not re.fullmatch("[0-9a-f]{64}", str(game.get("forecast_sha256"))):
                raise ValueError("NO_FROZEN_FORECAST")
            if idx in score_errors and (market != "ML" or league in ("MLS", "NFL")
                                        or game.get("model_p_home") is None):
                raise ValueError(score_errors[idx])
            key = idx, market, line
            if key not in cache:
                cache[key] = _law(game, market, line, scores[idx])
            row.update(cache[key])
            row["gap_pp"] = {side: 100*(p-row["no_vig"][side]) for side, p in row["model"].items()}
            row["status"] = "DIAGNOSTIC"
            record["compared"] += 1
            if market not in record["products"]:
                record["products"].append(market)
        except ValueError as exc:
            row["reason"] = str(exc)
            holds[str(exc)] += 1
            record["held"] += 1
    for (idx, book, period, market), block in grouped.items():
        if len({(r["line"], tuple(sorted(r["american"].items()))) for r in block}) > 1:
            for row in block:
                row["conflict"] = True
            conflicts.append(dict(event_id=games[idx]["event_id"], league=games[idx]["league"],
                                  operator=book, market=market, period=period, kind="REPORTED_OPEN",
                                  evidence=[{k: r[k] for k in ("provider", "line", "american", "source_sha256")}
                                            for r in block]))
    for g in summary:
        g["status"] = "DIAGNOSTIC" if g["compared"] else "HOLD"
        if not g["matched"]:
            g["reason"] = "NO_EXACT_EVENT_MATCH"
            holds[g["reason"]] += 1
        elif not g["compared"]:
            g["reason"] = "NO_COMPARABLE_MODEL_OR_PRICE"
    n = sum(g["compared"] for g in summary)
    warnings = _display_discrepancies(display, grouped)
    providers = Counter(r["provider"] for r in rows if r["status"] == "DIAGNOSTIC")
    timings = Counter(r["timing"] for r in rows if r["status"] == "DIAGNOSTIC")
    return dict(schema="research.source_market_review.v1", games=summary, rows=rows,
                conflicts=conflicts, display_discrepancies=warnings, holds=dict(holds),
                summary=dict(games=len(games), games_matched=sum(g["matched"] > 0 for g in summary),
                             games_compared=sum(g["compared"] > 0 for g in summary), matched=len(rows),
                             compared=n, held=len(rows)-n, conflicts=len(conflicts),
                             compared_by_provider=dict(providers), compared_by_timing=dict(timings),
                             display_discrepancies=len(warnings)),
                basis="No-vig by proportional normalization. Gaps conditional on decisive outcomes. "
                      "Assume refunded pushes and NFL ties, MLS three-way ML. No verified settlements.",
                forecast_input=False, action_authority=False, close_verified=False,
                publication_eligible=False, selection=False)


def _display_discrepancies(display, grouped):
    """Flag differences only. A one-sided VSiN opener has no verified orientation.

    Compare handicap *magnitude* or total only. Never map an isolated price to a side,
    count a held display as a price or resolve a conflict by taking an average.
    """
    warnings = []
    for idx, row in display:
        for market, field in (("ATS", "spread"), ("TOTAL", "total")):
            label = row["display"]["opening_display"].get(field)
            if not label:
                continue
            token = label.split()[0]
            if token.upper() == "PK":
                token = "0"
            if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", token):
                continue
            expected = abs(float(token))
            others = grouped.get((idx, row["operator"], row["period"], market), [])
            diff = [r for r in others if abs(r["line"]) != expected]
            if diff:
                warnings.append(dict(event_id=row["event_id"], league=row["league"],
                                     operator=row["operator"], period=row["period"], market=market,
                                     vsin_opening_display=label, source_sha256=row["source_sha256"],
                                     hold=row["reason"], status="DISPLAY_REVIEW_ONLY",
                                     witnesses=[{k: x[k] for k in ("provider", "line", "source_sha256")}
                                                for x in diff]))
    return warnings

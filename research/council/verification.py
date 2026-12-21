"""Rebuild council input from an independently pinned, read-only adapter export."""
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo
import datetime as dt
import hashlib
import io
import json
import math
import re
import zipfile

PT = ZoneInfo("America/Los_Angeles")
DEFAULTS_SHA = "8bbfb63ee0f8eeb99fc728fb25db3f1d9959c863ccb4f517abde058e3424b3eb"
FIELDS = {"winner": "ph", "winner_non_tie": "ph", "winner_3way": "p_home_draw_away",
          "margin": "margin", "total": "total"}
# Product ceilings also apply to held cases. An allowed product is not a default.
FULL = ("winner", "margin", "total")
SCOPE = {"NFL": ("winner_non_tie",), "MLB": ("winner",), "FBS": ("winner",),
         "FCS": ("winner",), "NBA": FULL, "WNBA": FULL, "NHL": FULL,
         "CBB": FULL, "MLS": ("winner_3way",)}
NATIVE = "cbb.men.d1.opponent_adjusted_score_residual.v1.research"
# Mirrors the independently pinned native contract in scripts/daily_card_workflow.py.
CBB_REVISION = "7efcddbba8d7b5fcc410cb6c4120be1fce44c522"
NBA_REFERENCE = "nba.window.reference.v1"
# The local review contract admits only these diagnostics, never as controls.
REFERENCES = {
    "NBA": {NBA_REFERENCE},
    "NHL": {"goalie.workload.v1"},
    "CBB": {"pace.conditional.v1", "pace.school.crosscheck.v1"},
    "MLS": {"mls.initial_causal_score.research.v1"},
    "NFL": {"nfl.integrated_context." + k + ".v1.research"
            for k in ("combined", "base", "travel", "availability")},
}


def SHA(data):
    return hashlib.sha256(data).hexdigest()


def check(ok, message):
    if not ok:
        raise ValueError(message)


def unique(items):
    obj = {}
    for k, v in items:
        check(k not in obj, "duplicate key " + k)
        obj[k] = v
    return obj


def parse(data):
    def invalid(x):
        raise ValueError("invalid number " + str(x))
    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid,
                      parse_float=lambda x: float(x) if math.isfinite(float(x)) else invalid(x))


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def clock(t):
    check(isinstance(t, str), "missing timestamp")
    value = dt.datetime.fromisoformat(t)
    check(value.utcoffset() == dt.timedelta(0), "UTC required")
    return value


def finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def text(x):
    return isinstance(x, str) and x and x == x.strip()


def schema(record, keys, label):
    check(type(record) is dict and record.keys() == set(keys.split()), "invalid " + label + " fields")


def file_bytes(root, path):
    check(text(path) and not Path(path).is_absolute() and ".." not in Path(path).parts
          and str(Path(path)) == path, "unsafe evidence path")
    p = root
    for part in Path(path).parts:
        p = p / part
        check(not p.is_symlink(), "symlink in evidence " + path)
    check(p.is_file() and p.resolve().is_relative_to(root), "missing evidence " + path)
    return p.read_bytes()


def registry():
    directory = Path(__file__).resolve().parent
    # A standalone installation carries the same pinned bytes. Never look in a packet.
    if directory.parent.name == "research":
        path = directory.parents[1] / "data/model_selection/defaults_v1.json"
    else:
        path = directory / "defaults_v1.json"
    raw = path.read_bytes()
    check(SHA(raw) == DEFAULTS_SHA, "defaults changed, review registry")
    return parse(raw)["profiles"]


def role_for(league, scope, model, products, defaults, competition):
    check(type(products) is list and products and all(text(p) for p in products)
          and len(set(products)) == len(products) and set(products) <= set(SCOPE[league]),
          "product ceiling " + league)
    if model in REFERENCES.get(league, ()):
        check(scope == ("REGULATION_90_STOPPAGE" if league == "MLS" else "DIAGNOSTIC"),
              "invalid reference scope")
        return "reference"
    check(league not in {"NBA", "NHL", "MLS", "FCS"}, "no eligible default " + league)
    check(competition == scope, "scope disagrees with schedule")
    if league == "CBB":
        check(scope == "MENS_D1_VERIFIED" and model == NATIVE, "invalid CBB control")
        return "control"
    for product in products:
        key = {"NFL": "nfl:winner", "FBS": "cfb:winner"}.get(league, league.lower()+":"+product)
        if league == "FBS" and scope == "FBS_VS_FBS_WEEK1":
            key += ":week1"
        profile = defaults.get(key)
        check(profile and profile["selection_status"] in {
              "PROVISIONAL_TESTED_DEFAULT", "BASELINE_VALIDATED_DEFAULT",
              "TESTED_SUBGROUP_DEFAULT", "TESTED_INCUMBENT_RETAINED"}
              and text(model) and profile["default_model_id"] == model
              and profile["scope"] == scope and profile["official_release"] is False
              and profile["action_authority"] is False, "no eligible default " + key)
    return "control"


def same_target(analytical, field, sample, n, sample_sd=None):
    """Sanity check only for a stream declared to sample the same estimand."""
    if field not in analytical:
        return
    expected = analytical[field]
    for target, estimate in zip(expected if isinstance(expected, list) else [expected],
                                sample if isinstance(sample, list) else [sample]):
        if sample_sd is None:
            # A two-sided Hoeffding bound with alpha 1e-6 for Bernoulli indicators.
            tolerance = math.sqrt(math.log(2e6)/(2*n)) if 0 < target < 1 else 0
        else:
            tolerance = 6 * sample_sd / math.sqrt(n)
        check(abs(target - estimate) <= tolerance + 1e-12, "sample disagrees with artifact " + field)


def read_array(data):
    """Use integer arithmetic for counts and sums. Never execute a model or unpickle."""
    import numpy as np
    check(data.startswith(b"\x93NUMPY"), "array must be an NPY file")
    stream = io.BytesIO(data)
    draws = np.load(stream, allow_pickle=False)
    check(stream.tell() == len(data) and draws.ndim in (1, 2) and len(draws) > 0
          and draws.dtype.kind in "iu" and draws.dtype.itemsize <= 4, "invalid retained draws")
    return draws


def recount(draws, mode, league, analytical):
    import numpy as np
    n = len(draws)
    if mode == "binary":
        check(league != "MLS" and draws.shape == (n,) and draws.min() >= 0
              and draws.max() <= 1, "invalid binary stream")
        wins = int(draws.sum(dtype=np.int64))
        same_target(analytical, "ph", wins/n, n)
        return dict(n=n, home_n=wins, ph=wins/n)
    check(mode == "scores" and draws.shape == (n, 2) and draws.min() >= 0
          and draws.max() <= 10000 and league not in ("NFL", "FBS", "FCS", "MLB"),
          "unsupported paired score stream")
    home, away = draws.astype(np.int64).T
    wins = int(np.count_nonzero(home > away))
    ties = int(np.count_nonzero(home == away))
    result = dict(n=n, home_n=wins, tie_n=ties)
    if league == "MLS":
        result["p_home_draw_away"] = [wins/n, ties/n, (n-wins-ties)/n]
        same_target(analytical, "p_home_draw_away", result["p_home_draw_away"], n)
    else:
        check(ties == 0, "unresolved final tie")
        result.update(ph=wins/n, margin=int((home-away).sum())/n,
                      total=int((home+away).sum())/n)
        same_target(analytical, "ph", wins/n, n)
        for field, values in (("margin", home-away), ("total", home+away)):
            if field in analytical:
                check(n > 1, "insufficient point draws")
                same_target(analytical, field, result[field], n, float(values.std(ddof=1)))
    return result


def validate_native(stream, draws, src):
    """Require the normalized native proof even for a winner-only description."""
    schema(stream, "format count sha256 producer_revision settlement packed_pair_sha256 "
                   "ncaa_start_utc", "native stream")
    check(stream["producer_revision"] == CBB_REVISION
          and stream["settlement"] == "FULL_GAME_INCLUDING_OVERTIME"
          and re.fullmatch(r"CBB:[0-9]+", src["fixture"]["event_id"])
          and src["fixture"]["status"] == "STATUS_SCHEDULED"
          and clock(stream["ncaa_start_utc"]) == clock(src["fixture"]["start_utc"]),
          "invalid CBB producer or settlement")
    check(stream["format"] == "scores" and draws.shape == (100000, 2)
          and draws.dtype.str == "<i4" and SHA(draws.tobytes()) == stream["packed_pair_sha256"],
          "invalid native score binding")
    check("winner" not in src["products"] or "ph" in src["analytical"],
          "missing analytical CBB winner")


def nba_reference(data, stream, fixture, analytical, issues):
    """Verify original archive, both payloads and their different estimands."""
    import numpy as np
    schema(stream, "format count sha256 support_count support_hash draw_hash seed issues",
           "NBA stream")
    check(stream["format"] == "nba_window_npz" and stream["issues"] == issues,
          "invalid NBA stream or holds")
    check(type(stream["support_count"]) is int and stream["support_count"] == 180
          and type(stream["count"]) is int and stream["count"] == 100000, "NBA counts")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            check(sorted(archive.namelist()) == ["draws.npy", "pairs.npy"], "invalid NBA members")
            def member(key, n, digest):
                info = archive.getinfo(key + ".npy")
                check(info.file_size <= n * 8 + 10240, "invalid NBA member size")
                array = read_array(archive.read(info))
                check(array.shape == (n, 2) and array.dtype.str == "<i4" and array.flags.c_contiguous
                      and SHA(array.tobytes()) == digest, "invalid NBA " + key)
                return array
            pairs = member("pairs", 180, stream["support_hash"])
            draws = member("draws", 100000, stream["draw_hash"])
    except (zipfile.BadZipFile, EOFError, RuntimeError) as exc:
        raise ValueError("invalid NBA archive") from exc

    key = fixture["event_id"].split(":")[1]
    seed = int(SHA((NBA_REFERENCE + key + stream["support_hash"]).encode())[:16], 16)
    check(type(stream["seed"]) is int and stream["seed"] == seed, "NBA seed mismatch")
    support = recount(pairs, "scores", "NBA", {})
    check(canonical(analytical) == canonical({k: support[k] for k in ("ph", "margin", "total")}),
          "NBA analytical values differ from support")
    empirical = recount(draws, "scores", "NBA", analytical)
    # Each already validated <i4 row has exactly eight bytes. Preserve pairing.
    check(np.isin(draws.view("<u8"), pairs.view("<u8")).all(), "NBA draw outside support")

    def interval(values):
        # Inverted CDF, using exact integer ranks and retaining duplicate rows.
        ordered = np.sort(values)
        return [int(ordered[(p * len(ordered) - 1) // 100]) for p in (5, 95)]

    home, away = pairs.astype(np.int64).T
    ranges = dict(M90=interval(home-away), T90=interval(home+away))
    return empirical, dict(support_count=len(pairs), seed=seed, ranges=ranges,
                           quantile_method="inverted_cdf", support_hash=stream["support_hash"],
                           draw_hash=stream["draw_hash"])


def valid_metric(field, value):
    if field == "p_home_draw_away":
        return (type(value) is list and len(value) == 3 and
                all(finite(x) and 0 <= x <= 1 for x in value) and abs(math.fsum(value)-1) <= 1e-12)
    return (finite(value) and (field != "ph" or 0 <= value <= 1)
            and (field != "total" or value >= 0))


def build_arm(binding, fixture, consume, at, defaults, issues, revision):
    check(type(binding) is dict, "invalid workflow binding")
    binding = binding.copy()
    trace = None
    if "trace" in binding:
        check("trace_sha256" in binding, "missing trace digest")
        trace = consume(binding.pop("trace"), binding.pop("trace_sha256"))
    schema(binding, "model forecast proof draws draws_sha256", "workflow binding")
    src = parse(consume(binding["forecast"], binding["proof"]))
    schema(src, "fixture model scope products issued cutoff market_input action_authority "
                "analytical stream", "forecast")
    check(canonical(src["fixture"]) == canonical(fixture), "source fixture mismatch")
    check(src["market_input"] is False and src["action_authority"] is False, "authority or market input")
    check(clock(src["cutoff"]) <= clock(src["issued"]) <= at
          and clock(src["issued"]) < clock(fixture["start_utc"]), "invalid arm receipt")
    league = fixture["event_id"].split(":")[0]
    name, products = src["model"], src["products"]
    check(text(name) and name == binding["model"] and text(src["scope"]), "model mismatch")
    role = role_for(league, src["scope"], name, products, defaults, fixture["competition"])
    arm = dict(name=name, role=role, products=products, issued=src["issued"],
               cutoff=src["cutoff"], proof=binding["proof"], source=binding["forecast"], scope=src["scope"])
    analytic = src["analytical"]
    fields = {FIELDS[p] for p in products}
    check(type(analytic) is dict and analytic.keys() <= fields, "unsupported analytical field")
    for field, value in analytic.items():
        check(valid_metric(field, value), "invalid " + field)
    empirical = {}
    stream = src["stream"]
    if league == "NFL" and role == "control":
        check("ph" in analytic, "missing analytical NFL winner")
    if name in (NBA_REFERENCE, NATIVE):
        check(type(stream) is dict, "missing required retained stream")
    if stream is None:
        check(binding["draws"] is None and binding["draws_sha256"] is None, "undeclared draws")
    else:
        check(type(stream) is dict and "sha256" in stream, "invalid stream")
        check(stream["sha256"] == binding["draws_sha256"], "forecast and workflow disagree on draws")
        data = consume(binding["draws"], stream["sha256"])
        if name == NBA_REFERENCE:
            check(fields == {"ph", "margin", "total"}, "incomplete NBA reference products")
            empirical, support = nba_reference(data, stream, fixture, analytic, issues)
            arm.update(support)
        else:
            draws = read_array(data)
            if name == NATIVE:
                validate_native(stream, draws, src)
                arm["producer_revision"] = CBB_REVISION
            else:
                schema(stream, "format count sha256", "stream")
            empirical = recount(draws, stream["format"], league, analytic)
            if name == NATIVE:
                # A paired stream can back a winner-only case without adding products.
                for key in {"ph", "margin", "total"} - fields:
                    empirical.pop(key, None)
        check(type(stream["count"]) is int and stream["count"] == empirical["n"], "draw count mismatch")
        check((empirical.keys() & set(FIELDS.values())) <= fields, "stream products exceed scope")
        arm.update(empirical=empirical, draws=binding["draws"], draws_sha256=stream["sha256"])
    for field in sorted(fields):
        value = analytic.get(field, empirical.get(field))
        check(valid_metric(field, value), "missing or invalid " + field)
        arm[field] = value
    arm["analytical_fields"] = sorted(analytic)
    if trace is not None:
        if __package__:
            from .feature_evidence import verify_trace
        else:
            from feature_evidence import verify_trace
        arm.update(trace_sha256=SHA(trace), consumption=verify_trace(trace, fixture, arm, revision))
    return arm


def rebuild(evidence, pin):
    """The operator supplies the authority SHA separately, never from the packet."""
    check(evidence is not None and pin, "external evidence and authority SHA required")
    check(not Path(evidence).is_symlink(), "linked evidence root")
    root = Path(evidence).resolve(strict=True)
    raw = file_bytes(root, "authority.json")
    check(SHA(raw) == pin, "independent authority digest mismatch")
    authority = parse(raw)
    schema(authority, "schema files", "authority")
    check(authority["schema"] == "council.sources.v2", "wrong authority version")
    inventory = authority["files"]
    required = {"revision", "workflow.json", "schedule.json"}
    check(type(inventory) is dict and required <= inventory.keys(), "missing receipt")
    consumed = set()

    def consume(path, digest=None):
        check(path in inventory and path not in consumed, "missing or reused artifact " + str(path))
        consumed.add(path)
        data = file_bytes(root, path)
        actual = SHA(data)
        check(actual == inventory[path], "changed evidence " + path)
        if path not in required:
            check(actual == digest, "incorrect proof " + path)
        return data

    revision = consume("revision").decode().strip()
    workflow = parse(consume("workflow.json"))
    schema(workflow, "revision observed_utc slate events schedule_sha256 defaults_sha256", "workflow")
    check(workflow["schedule_sha256"] == inventory["schedule.json"]
          and workflow["defaults_sha256"] == DEFAULTS_SHA, "schedule or defaults receipt mismatch")
    check(re.fullmatch("[a-f0-9]{40}", revision) and workflow["revision"] == revision, "wrong revision")
    at = clock(workflow["observed_utc"])
    check(at <= dt.datetime.now(dt.UTC), "future receipt")
    schedule = parse(consume("schedule.json"))
    check(type(schedule) is list and schedule and type(workflow["events"]) is dict,
          "missing schedule or workflow events")
    groups, events, seen = defaultdict(list), [], set()
    defaults = registry()
    for fixture in schedule:
        schema(fixture, "event_id home away home_id away_id neutral start_utc status competition", "schedule")
        eid = fixture["event_id"]
        check(text(eid), "invalid event id")
        league, sep, suffix = eid.partition(":")
        check(league in SCOPE and sep and text(suffix) and ":" not in suffix and eid not in seen,
              "unknown or duplicate event")
        seen.add(eid)
        check(all(text(fixture[k]) for k in ("home","away","home_id","away_id","status","competition"))
              and fixture["home"] != fixture["away"] and fixture["home_id"] != fixture["away_id"]
              and type(fixture["neutral"]) is bool, "invalid fixture identity")
        check(clock(fixture["start_utc"]).astimezone(PT).date().isoformat() == workflow["slate"],
              "Pacific slate mismatch")
        entry = workflow["events"].get(eid)
        schema(entry, "group issues arms", "event receipt")
        check(text(entry["group"]) and type(entry["issues"]) is list and all(map(text, entry["issues"]))
              and type(entry["arms"]) is list and (entry["arms"] or entry["issues"]), "missing arms or hold")
        arms = [build_arm(b, fixture, consume, at, defaults, entry["issues"], revision) for b in entry["arms"]]
        check(len({a["name"] for a in arms}) == len(arms), "duplicate model")
        events.append(dict(fixture, issues=entry["issues"], arms=arms))
        groups[entry["group"]].append(eid)
    check(seen == workflow["events"].keys(), "schedule coverage mismatch")
    check(consumed == inventory.keys(), "unbound evidence")
    return dict(revision=revision, slate=workflow["slate"], observed_utc=workflow["observed_utc"],
                authority_sha256=pin, defaults_sha256=DEFAULTS_SHA, evidence=inventory,
                groups=dict(groups), events=events)


def review_receipt(arms):
    return dict(evidence=dict(path="authority.json", utc=arms["observed_utc"],
                              sha256=arms["authority_sha256"]),
                verification=dict(command="python3 -B council.py RUN_DIR --evidence SOURCE_DIR --authority-sha256 " + arms["authority_sha256"] + " --verify",
                                  output=dict(arms_sha256=SHA(canonical(arms)),
                                              events=len(arms["events"]), files=len(arms["evidence"]))))


def review_valid(review, receipt):
    schema(review, "finding evidence verification challenge limitations disposition", "review")
    check(all(text(review[k]) for k in ("finding", "challenge", "limitations"))
          and review["disposition"] in ("SUPPORTED", "DISPUTED", "HELD"), "incomplete review")
    for field in receipt:
        check(canonical(review[field]) == canonical(receipt[field]), "unverified review " + field)

"""Verify retained research evidence, freeze a review, and enforce six independent ballots."""
import argparse
import datetime as dt
import json
from collections import Counter
from pathlib import Path

if __package__:
    from . import skill_catalog
    from .verification import (FIELDS, SCOPE, SHA, canonical, check, clock, parse, rebuild,
                               review_receipt, review_valid, schema, text)
else:
    import skill_catalog
    from verification import (FIELDS, SCOPE, SHA, canonical, check, clock, parse, rebuild,
                              review_receipt, review_valid, schema, text)

ROLES = ("control", "challenger", "personnel", "football", "uncertainty", "governance")
FEATURE_ROLES = ("control", "governance")
INSTRUCTIONS = Path(__file__).with_name("instructions.txt").read_bytes()
FILES = ("arms.json", "findings.json", "cases.json", "instructions.txt")
RED = dict(release="RED_HOLD", qualification="NO_PICK", action="ACTION_OFF",
           official_units=0, market_overlay=False, publication="INELIGIBLE",
           predictive_validation="HOLD", model_change=False, registered=False)


def read_packet_file(folder, name):
    path = folder/name
    check(path.is_file() and not path.is_symlink(), "missing or linked packet file")
    return path.read_bytes()


def check_instructions(raw):
    index = skill_catalog.build()
    check(set(index["tracks"]) == set(SCOPE) and tuple(index["routes"]) == ROLES,
          "catalog scope mismatch")
    check(("Reference catalog SHA-256 " + index["sha256"]) in INSTRUCTIONS.decode().splitlines(),
          "unbound council catalog")
    check(INSTRUCTIONS.strip() and raw == INSTRUCTIONS, "council v2 instructions required")
    return index


def eligible_citations(event):
    """Only call on events matched byte-for-byte to the independent rebuild."""
    return [dict(model=arm["name"], trace_sha256=arm["trace_sha256"], product=row["product"],
                 group=row["group"], name=row["name"])
            for arm in event["arms"] if arm["role"] == "control"
            for row in arm.get("consumption", []) if row["status"] == "VERIFIED"]


def brief(folder, role, evidence, pin):
    """Generate a blank first-round worksheet without opening peer submissions."""
    index = check_instructions(read_packet_file(folder, "instructions.txt"))
    arms = parse(read_packet_file(folder, "arms.json"))
    receipt = verify(arms, evidence, pin)
    sections = INSTRUCTIONS.decode().replace("\r\n", "\n").strip().split("\n\n")
    matches = [s for s in sections if s.startswith(role + " | ")]
    check(len(matches) == 1, "missing or ambiguous role assignment")
    checks = {e["event_id"]: dict(status=None, note="") for e in arms["events"]}
    extra = {"skills": skill_catalog.worksheet(index, role, (key.split(":")[0] for key in checks))}
    if role in FEATURE_ROLES:
        extra["eligible_citations"] = {e["event_id"]: eligible_citations(e) for e in arms["events"]}
        for item in checks.values():
            item["citations"] = []
    return dict(protocol="council.v2", instructions_sha256=SHA(INSTRUCTIONS), **extra,
                assignment=matches[0], review=dict(role=role, round="finding", checks=checks,
                finding="", challenge="", limitations="", disposition=None, **receipt))


def packet(folder):
    raw = {f: read_packet_file(folder, f) for f in FILES}
    check_instructions(raw["instructions.txt"])
    manifest = "".join(f"{SHA(b)}  {k}\n" for k, b in raw.items()).encode()
    return manifest, [parse(raw[f]) for f in FILES[:3]]


def mismatch(actual, expected, where="arms"):
    """Return only a mismatch location. Never echo supplied values into logs."""
    if type(actual) is not type(expected):
        return where
    if isinstance(expected, dict):
        if actual.keys() != expected.keys():
            return where + " (field set)"
        children = expected.keys()
    elif isinstance(expected, list):
        if len(actual) != len(expected):
            return where + " (length)"
        children = range(len(expected))
    else:
        return None if canonical(actual) == canonical(expected) else where
    for key in children:
        diff = mismatch(actual[key], expected[key], f"{where}.{key}")
        if diff:
            return diff
    return None


def verify(arms, evidence, pin):
    expected = rebuild(evidence, pin)
    # Strict canonical equality also rejects true in place of 1 and arbitrary extra metrics.
    if canonical(arms) != canonical(expected):
        raise ValueError("packet differs from verified sources at " + mismatch(arms, expected))
    return review_receipt(expected)


def validate_review(review, role, phase, events, receipt):
    check(type(review) is dict and review.get("role") == role, "incorrect review role")
    check(review.get("round") == phase, "incorrect review round")
    checks = review.get("checks")
    check(type(checks) is dict and checks.keys() == events.keys(), "incomplete event checks")
    for eid, item in checks.items():
        schema(item, "status note citations" if role in FEATURE_ROLES else "status note", "event check")
        if role in FEATURE_ROLES:
            allowed = {canonical(c) for c in eligible_citations(events[eid])}
            cited = item["citations"]
            check(type(cited) is list and (cited or item["status"] == "HOLD"),
                  "verified feature citation or HOLD required " + eid)
            unique = {canonical(c) for c in cited}
            check(len(unique) == len(cited) and unique <= allowed, "unverified feature citation " + eid)
        check(item["status"] in ("REVIEWED", "HOLD") and text(item["note"]), "invalid event check")
    review_valid({k: v for k, v in review.items() if k not in ("role", "round", "checks")}, receipt)


def reject_copies(reviews):
    # The receipt and assigned role cannot establish independent review.
    seen = {}
    for review in reviews:
        # Structured evidence must not disguise a verbatim peer review.
        notes = {eid: item["note"] for eid, item in review["checks"].items()}
        content = canonical([review[k] for k in ("finding", "challenge", "limitations")] + [notes])
        owner = seen.setdefault(content, review["role"])
        check(owner == review["role"], "copied review across roles")


def validate(inputs, evidence, pin):
    arms, findings, cases = inputs
    receipt = verify(arms, evidence, pin)
    check(type(findings) is dict and findings.keys() == set(ROLES), "missing findings")
    groups = arms["groups"]
    check(type(cases) is dict and groups.keys() == cases.keys(), "case mismatch")
    events = {e["event_id"]: e for e in arms["events"]}
    for role, finding in findings.items():
        validate_review(finding, role, "finding", events, receipt)
    reject_copies(findings.values())
    lookup = {}
    for key, ids in groups.items():
        case = cases[key]
        schema(case, "products options issue", "case")
        products, options = case["products"], case["options"]
        for values in (products, options):
            check(type(values) is list and all(map(text, values)) and len(set(values)) == len(values),
                  "invalid case list")
        check(products and text(case["issue"]) and "HOLD" not in options, "invalid case")
        for eid in ids:
            lookup[eid] = key
            event = events[eid]
            league = eid.split(":")[0]
            check(set(products) <= set(SCOPE[league]), "unsupported product " + eid)
            models = {a["name"]: a for a in event["arms"]}
            if options:
                check(not event["issues"] or
                      (league == "NFL" and products == ["winner_non_tie"] and
                       set(event["issues"]) <= {"REDUCED CONTEXT", "NO JOINT OR TOTAL"}),
                      "unresolved input hold " + eid)
            for name in options:
                check(name in models and models[name]["role"] == "control", "unavailable control " + eid)
                check(set(products) <= set(models[name]["products"]), "out-of-scope product")
    return receipt, events, lookup


def separate(folder, evidence):
    check(evidence is not None, "external evidence required")
    check(not Path(evidence).is_symlink(), "linked evidence root")
    src = Path(evidence).resolve()
    dst = folder.resolve()
    check(not dst.is_relative_to(src) and not src.is_relative_to(dst), "use separate evidence directory")


def freeze(folder, evidence, pin):
    separate(folder, evidence)
    if (folder/"packet.sha256").exists():
        raise FileExistsError("packet already frozen")
    manifest, inputs = packet(folder)
    validate(inputs, evidence, pin)
    check((folder/"ballots").is_dir() and not (folder/"ballots").is_symlink()
          and not any((folder/"ballots").iterdir()), "ballots must start empty")
    with (folder/"packet.sha256").open("xb") as stream:
        stream.write(manifest)
    return SHA(manifest)


def assess(folder, evidence, expected, pin):
    separate(folder, evidence)
    manifest, inputs = packet(folder)
    check(expected == SHA(manifest) and manifest == read_packet_file(folder, "packet.sha256"), "packet changed")
    receipt, events, lookup = validate(inputs, evidence, pin)
    arms, findings, cases = inputs
    ballot_dir = folder/"ballots"
    check(not ballot_dir.is_symlink() and {p.name for p in ballot_dir.iterdir()} == {r+".json" for r in ROLES},
          "incomplete or unexpected panel")
    ballots, hashes = {}, {}
    for role in ROLES:
        path = ballot_dir/(role+".json")
        check(path.is_file() and not path.is_symlink(), "invalid ballot file")
        raw = path.read_bytes()
        b = parse(raw)
        schema(b, "reviewer packet choices overrides review", "ballot")
        check(b["reviewer"] == role and b["packet"] == expected, "invalid ballot " + role)
        validate_review(b["review"], role, "ballot", events, receipt)
        check(type(b["choices"]) is dict and type(b["overrides"]) is dict
              and b["choices"].keys() == cases.keys() and b["overrides"].keys() <= events.keys(),
              "missing or extra votes")
        for key, votes in list(b["choices"].items()) + [(lookup[i], v) for i, v in b["overrides"].items()]:
            check(type(votes) is list and len(votes) == len(cases[key]["products"]) and
                  all(v == "HOLD" or v in cases[key]["options"] for v in votes), "ineligible vote " + role)
        ballots[role] = b
        hashes[role] = SHA(raw)

    reject_copies([*findings.values(), *(b["review"] for b in ballots.values())])
    objections = {r: [findings[r]["disposition"], ballots[r]["review"]["disposition"]] for r in ROLES}
    objections = {r: ds for r, ds in objections.items() if ds != ["SUPPORTED", "SUPPORTED"]}
    now = dt.datetime.now(dt.UTC)
    rows = []
    for eid, e in events.items():
        key = lookup[eid]
        case = cases[key]
        models = {a["name"]: a for a in e["arms"]}
        local_holds = {r: [review["round"] for review in (findings[r], ballots[r]["review"])
                           if review["checks"][eid]["status"] == "HOLD"] for r in ROLES}
        local_holds = {r: phases for r, phases in local_holds.items() if phases}
        for j, product in enumerate(case["products"]):
            votes = {r: b["overrides"].get(eid, b["choices"][key])[j] for r, b in ballots.items()}
            choice = next(iter(votes.values()))
            reasons = []
            if clock(e["start_utc"]) <= now:
                reasons.append("POST_START")
            if e["status"] != "STATUS_SCHEDULED":
                reasons.append("SCHEDULE_HOLD")
            if not case["options"]:
                reasons.append("NO_ADMISSIBLE_ARM")
            if local_holds:
                reasons.append("EVENT_REVIEW_HOLD")
            if objections:
                reasons.append("REVIEW_HOLD")
            if len(set(votes.values())) != 1:
                reasons.append("DISSENT")
            elif choice == "HOLD":
                reasons.append("PANEL_HOLD")
            # One supported product cannot clear a different head or a different arm.
            if choice != "HOLD" and len(set(votes.values())) == 1 and any(
                    not any(c["model"] == choice and c["product"] == product
                            for c in review["checks"][eid]["citations"])
                    for role in FEATURE_ROLES for review in (findings[role], ballots[role]["review"])):
                reasons.append("FEATURE_EVIDENCE_HOLD")
            value = None if reasons else models[choice][FIELDS[product]]
            rows.append(dict(event=eid, away=e["away"], home=e["home"], start=e["start_utc"],
                             product=product, case=key, primary=None if reasons else choice,
                             value=value, votes=votes, local_holds=local_holds, reasons=reasons, context=case["issue"], issues=e["issues"]))
    return dict(protocol="council.v2", instructions_sha256=SHA(INSTRUCTIONS), findings=findings,
                scope="Existing research descriptions only", **RED, slate=arms["slate"],
                revision=arms["revision"], packet=expected, reviewed=now.isoformat(),
                receipt=receipt, objections=objections, ballot_hashes=hashes,
                review={r: b["review"] for r, b in ballots.items()}, events=len(events),
                supported=dict(Counter(x["product"] for x in rows if x["primary"])),
                held=sum(x["primary"] is None for x in rows), rows=rows)


def write_json(path, obj):
    data = json.dumps(obj, indent=2, allow_nan=False).encode()
    with path.open("xb") as stream:
        stream.write(data)
    return SHA(data)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--evidence", type=Path, required=True)
    p.add_argument("--authority-sha256", dest="pin", required=True)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", action="store_true")
    mode.add_argument("--brief", choices=ROLES)
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--freeze", action="store_true")
    mode.add_argument("--expected")
    args = p.parse_args()
    folder, evidence, pin = args.folder, args.evidence, args.pin
    separate(folder, evidence)
    if args.prepare or args.verify:
        check_instructions(read_packet_file(folder, "instructions.txt"))
    if args.prepare:
        arms = rebuild(evidence, pin)
        write_json(folder/"arms.json", arms)
        print(json.dumps(review_receipt(arms), sort_keys=True))
    elif args.brief:
        print(json.dumps(brief(folder, args.brief, evidence, pin), indent=2))
    elif args.verify:
        receipt = verify(parse(read_packet_file(folder, "arms.json")), evidence, pin)
        print(json.dumps(receipt, sort_keys=True))
    elif args.freeze:
        print(freeze(folder, evidence, pin))
    else:
        result = assess(folder, evidence, args.expected, pin)
        result["reviewer_code_sha256"] = SHA(Path(__file__).read_bytes())
        result["verifier_code_sha256"] = SHA(Path(__file__).with_name("verification.py").read_bytes())
        digest = write_json(folder/"decision.json", result)
        print(result["events"], result["supported"], result["held"], digest)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, OverflowError, AttributeError) as exc:
        raise SystemExit(f"Council blocked: {exc}") from exc

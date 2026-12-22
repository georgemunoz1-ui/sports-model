"""Rebuild council reference routes offline. Never import or run vendor content."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
PINS = {
    ".agents/council-sources.json": "60eb868de824e55237b5d9c6ae5f04f41e32b17223ba7d3892343a50b758cf80",
    "skills-lock.json": "4747576c4266b2a417ee2a216e95746a22f4c237f2cb6c13aa8c3f16e3c57542",
    ".agents/osmani-LICENSE": "6f202f8bd568cd730dbb2b0d1f8e243bc74c2fa1f64dbce9b2c7ea08bd5c9fd7",
    ".agents/pocock-LICENSE": "0e7ac423bf2c6e223b7c5b156f8cf72da49d748e56a1641402c31f22ad07dbb5",
    ".agents/pstack-LICENSE": "bc957ca6bee02792566a1a028d105e02e247c6e77cf057061674273da77b200e",
}

# First item matches the fixed method in instructions.txt. Remaining entries
# are a lookup index, including manual and in-progress tools for operator review.
SEATS = {
    "control": """source-driven-development api-and-interface-design architect
        codebase-design context-engineering domain-modeling grill-with-docs
        improve-codebase-architecture in-your-own-words interrogate
        principle-foundational-thinking principle-model-the-domain recall research
        spec-driven-development technical-writing writing-for-agents wayfinder why""",
    "challenger": """tdd arena constraint-driven-development create-verification-skill
        create-formal-verification-skill grill-me grilling idea-refine implement
        implement-spec incremental-implementation principle-attack-the-premise
        principle-exhaust-the-design-space principle-redesign-from-first-principles
        principle-test-behavior-not-implementation prototype pstack-tdd reframe
        scaffold-exercises sharpen test-driven-development to-spec""",
    "personnel": """principle-boundary-discipline ask-matt claude-handoff ea
        handoff interview-me ketchup ketchup-video loop-me observability-and-instrumentation
        principle-guard-the-context-window principle-make-operations-idempotent
        principle-separate-before-serializing-shared-state principle-type-system-discipline
        statechart to-questionnaire triage""",
    "football": """code-review accessibility-engineering browser-testing-with-devtools
        code-review-and-quality code-simplification frontend-ui-engineering how
        make-bot-ui migrate-to-shoehorn no-comments no-prose perfect-docs
        principle-experience-first principle-minimize-reader-load pstack-teach
        setup-ts-deep-modules teach typescript-best-practices unslop writing-beats
        writing-fragments writing-shape""",
    "uncertainty": """principle-explain-the-number benchmark-checklist blast-radius
        bro correct debugging-and-error-recovery diagnosing-bugs figure-it-out
        maintain-formal-verification-skill maintain-verification-skill performance-optimization
        principle-fix-root-causes principle-prove-it-works principle-subtract-before-you-add
        reflect retro show-me-your-work wait-what""",
    "governance": """doubt-driven-development automate-me ci-cd-and-automation
        deprecation-and-migration documentation-and-adrs git-guardrails-claude-code
        git-workflow-and-versioning planning-and-task-breakdown poteto-help poteto-mode pr
        principle-build-the-lever principle-encode-lessons-in-structure
        principle-laziness-protocol principle-migrate-callers-then-delete-legacy-apis principle-never-block-on-the-human
        principle-outcome-oriented-execution principle-sequence-verifiable-units
        security-and-hardening setup-matt-pocock-skills setup-pstack shipping-and-launch
        software-factory swarm to-tickets using-agent-skills wizard""",
}
TRACKS = {
    "NFL": "Separate the selected QB and contextual arms. Verify the non-tie denominator.",
    "FBS": "Check FBS competition and scope before comparing winner arms.",
    "FCS": "Keep FCS fixtures distinct and hold any unsupported default.",
    "MLB": "Verify the winner arm and pregame pitcher identity.",
    "NBA": "Check availability timestamps and distinguish window references from controls.",
    "WNBA": "Require team, event and time bindings for availability evidence.",
    "NHL": "Keep goalie workload diagnostic and check the settlement period.",
    "CBB": "Check the native revision and separate pace cross-checks from control inputs.",
    "MLS": "Preserve the three outcomes and regulation plus stoppage time scope.",
}


def checked(path, digest):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"missing or linked council file {path}")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"council digest mismatch {path}")
    return raw


def build(root=ROOT):
    base = root / ".agents"
    folder = base / "skills"
    if base.is_symlink() or folder.is_symlink():
        raise ValueError("linked council directory")
    pinned = {k: checked(root / k, v) for k, v in PINS.items()}
    manifest = json.loads(pinned[".agents/council-sources.json"])
    lock = json.loads(pinned["skills-lock.json"])["skills"]
    files = manifest["files"]
    seen, skills = set(), {}
    for path in sorted(folder.rglob("*")):
        if path.is_symlink():
            raise ValueError("linked council entry")
        if path.is_dir():
            continue
        rel = path.relative_to(folder).as_posix()
        raw = checked(path, files.get(rel))
        seen.add(rel)
        if path.name != "SKILL.md" or path.parent.parent != folder:
            continue
        name = path.parent.name
        meta = raw.decode().split("---", 2)[1]
        if not re.search(rf"(?m)^name:\s*['\"]?{re.escape(name)}['\"]?\s*$", meta):
            raise ValueError(f"skill name mismatch {name}")
        entry = lock.get(name, {})
        source = entry.get("source", "cursor/plugins").split("/")[0]
        manual = "disable-model-invocation: true" in meta
        skills[name] = dict(source=source, file=".agents/skills/" + rel, sha256=files[rel],
                            manual_only=manual, in_progress="/in-progress/" in entry.get("skillPath", ""))
    routes = {seat: names.split() for seat, names in SEATS.items()}
    if seen != files.keys() or len(skills) != 125:
        raise ValueError("incomplete council inventory")
    if Counter(n for row in routes.values() for n in row) != Counter(skills.keys()):
        raise ValueError("missing or duplicate council routing")
    data = dict(version=1, policy="REFERENCE_ONLY", sources=manifest["sources"], pins=PINS,
                skills=skills, routes=routes, tracks=TRACKS)
    data["sha256"] = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    return data


def worksheet(index, role, leagues):
    names = index["routes"][role]
    return dict(catalog_sha256=index["sha256"], policy=index["policy"], method=names[0],
                references={name: index["skills"][name] for name in names},
                track_checks={key: index["tracks"][key] for key in sorted(set(leagues))})


if __name__ == "__main__":
    print(json.dumps(build(), sort_keys=True, indent=2))

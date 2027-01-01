"""Verify the original freeze and the exact AUTH-8 append already present on main."""
import json
from pathlib import Path
import subprocess

ORIGINAL = "4cb28e9912614a4d2f7a9f277be7680b431b8bae"
AUTH8 = "5d0a02a47b880968adf1a8db847dbcfbc6915ef9"
LEDGER = "AUTHORIZATIONS.md"
PROTECTED = ("models/current", "models/nfl/contextual", "models/nfl/modes",
             "pipelines/cards/adapters", "data")


def verify(root, original=ORIGINAL, auth8=AUTH8):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root)

    changed = git("diff", "--name-status", "--diff-filter=MDRT", original, "HEAD", "--", *PROTECTED)
    if changed:
        raise ValueError("Protected original files changed: " + changed.decode(errors="replace"))

    # AUTH-8 is the sole accepted extension. Require an exact match including Git mode.
    # A new append, even one on another merged branch, requires separate review.
    frozen = git("show", f"{original}:{LEDGER}")
    approved = git("show", f"{auth8}:{LEDGER}")
    if not frozen or not approved.startswith(frozen) or len(approved) == len(frozen):
        raise ValueError("AUTH-8 must extend the original ledger without edits")
    if git("ls-tree", "HEAD", "--", LEDGER) != git("ls-tree", auth8, "--", LEDGER):
        raise ValueError("Protected authorization ledger differs from AUTH-8")
    if (root / LEDGER).is_symlink() or (root / LEDGER).read_bytes() != approved:
        raise ValueError("Authorization ledger checkout changed")

    before = json.loads(git("show", original + ":state.json"))
    after = json.loads((root / "state.json").read_bytes())
    if not before.items() <= after.items():
        raise ValueError("Existing state changed")
    prior_journal = git("show", original + ":docs/progress.md")
    if not (root / "docs/progress.md").read_bytes().startswith(prior_journal):
        raise ValueError("Journal rewritten")


if __name__ == "__main__":
    verify(Path(__file__).resolve().parents[1])
    print("ORIGINAL_FORECASTS_STATES_DEFAULTS_NUMERICAL_SOURCES_PRESERVED")

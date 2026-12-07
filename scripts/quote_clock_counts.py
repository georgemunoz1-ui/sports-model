"""Clock coverage of the displayed contract sides. No prices or times are synthesized."""
from collections import Counter


def clock_class(snapshot):
    if snapshot.get("observed") and snapshot.get("clock_basis") != "RETRIEVAL_ONLY":
        return "provider_observed"
    return "retrieval_only" if snapshot.get("retrieved") else "missing"


def quote_counts(contracts):
    counts = Counter(clock_class(c["snapshot"]) for c in contracts)
    return {"quoted_sides": len(contracts), "untimed_quote_sides": counts["missing"] + counts["retrieval_only"]}


def clock_notice(rows):
    if any("quoted_sides" not in r or "untimed_quote_sides" not in r for r in rows):
        return "Quote-clock counts unavailable for these rows."
    if any(type(r[k]) is not int for r in rows for k in ("quoted_sides", "untimed_quote_sides")) or any(
            not 0 <= r["untimed_quote_sides"] <= r["quoted_sides"] for r in rows):
        raise ValueError("INVALID_QUOTE_CLOCK_COUNTS")
    total = sum(r["quoted_sides"] for r in rows)
    missing = sum(r["untimed_quote_sides"] for r in rows)
    if not total:
        return "Displayed quote sides: 0."
    return (f"Provider observation time missing on {missing} of {total} displayed quote sides. "
            "Untimed sides are excluded from same-cutoff comparisons and closing-line value.")

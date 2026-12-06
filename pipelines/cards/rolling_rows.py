"""Translate a settled supplemental report to the same schema as the rolling scorer."""

from models.common import discrete_research as D


def quote_labels_compatible(q, lane):
    """A quote label can disqualify a vintage; it never authenticates a clock or a price."""
    fields = (q.get("vintage"), q.get("cohort"))
    if any(x is not None and not isinstance(x, str) for x in fields):
        return False
    vintage, cohort = (str(x or "").strip().upper() for x in fields)
    if lane == "SAME_CUTOFF":
        # Old snapshots may lack both labels. Other callers must still verify
        # clocks, original bytes, book and the exact contract as applicable.
        return all(x in {"", "AT_CUTOFF", "SAME_CUTOFF", "CUTOFF"} for x in (vintage, cohort))
    if lane == "RETROSPECTIVE_CLOSE":
        # Preserve the explicit close-vintage requirement; a cohort label
        # alone cannot authenticate a terminal quote or repair conflicting labels.
        return vintage in {"CLOSE", "CLOSING"} and cohort in {"", "CLOSE", "CLOSING", "RETROSPECTIVE_CLOSE"}
    raise ValueError("UNKNOWN_QUOTE_LANE")


def digest_quote(q):
    return (
        q["provider"],
        q["product"],
        q["settlement"],
        q["source_sha256"],
        q["retrieved"],
        q.get("observed"),
        q["line"],
        q["side"],
    )


def paired_price(q, quotes):
    opposite = {"HOME": "AWAY", "AWAY": "HOME", "OVER": "UNDER", "UNDER": "OVER"}
    if q["product"] == "moneyline" and q["settlement"] == "REGULATION_90_STOPPAGE":
        implied = {}
        for side in ("HOME", "AWAY", "DRAW"):
            a = (quotes.get((*digest_quote(q)[:-1], side)) or {}).get("american_odds")
            if type(a) == int and abs(a) >= 100:
                implied[side] = 100 / (100 + a) if a > 0 else a / (a - 100)
        return dict(
            provider=q["provider"],
            line=None,
            observed=q.get("observed"),
            retrieved=q["retrieved"],
            p=implied[q["side"]] / sum(implied.values()) if len(implied) == 3 else None,
        )
    partner_line = -q["line"] if q["product"] == "margin" else q["line"]
    partner_key = (*digest_quote(q)[:-2], partner_line, opposite[q["side"]])

    def implied(record):
        a = record.get("american_odds") if record else None
        if type(a) is not int or abs(a) < 100:
            return None
        return 100 / (100 + a) if a > 0 else a / (a - 100)

    a, b = implied(q), implied(quotes.get(partner_key))
    return dict(
        provider=q["provider"],
        line=q["line"],
        observed=q.get("observed"),
        retrieved=q["retrieved"],
        p=a / (a + b) if a and b else None,
    )


def export(report, graded, finals):
    games = {r["event_id"]: r for r in report["rows"]}
    final_map = {(r["event_id"], r["settlement"]): r for r in finals["results"]}
    out = []

    def collect(block):
        points = {
            (r["event_id"], r["model"], r["product"]): r for r in block["point_errors"]
        }
        for c in block["contracts"]:
            q = c["snapshot"]
            row = games[c["event_id"]]
            all_quotes = [x["snapshot"] for x in row["contracts"]]
            quotes = {digest_quote(x): x for x in all_quotes}
            probs = c["probabilities"]
            decisive = probs["win"] + probs["loss"]
            if not decisive or probs.get("half_win") or probs.get("half_loss"):
                continue
            product, side = q["product"], q["side"]
            forecasts = {}
            for comp in row.get("comparisons", []):
                if (
                    comp["kind"] == "external_forecast"
                    and all(
                        comp.get(k) == q[k]
                        for k in ("line", "product", "settlement", "side")
                    )
                    and comp.get("p_decisive") is not None
                ):
                    if comp["provider"] in forecasts:
                        raise ValueError("AMBIGUOUS_EXTERNAL_BENCHMARK")
                    p = D.finite(comp["p_decisive"])
                    if not 0 <= p <= 1:
                        raise ValueError("INVALID_EXTERNAL_PROBABILITY")
                    forecasts[comp["provider"]] = dict(
                        provider=comp["provider"],
                        kind=comp["kind"],
                        market_input=comp.get("market_input"),
                        source_sha256=comp["source_sha256"],
                        retrieved=comp["retrieved"],
                        p=p,
                        observed=comp["observed"],
                        line=q["line"],
                    )
            comparisons = list(forecasts.values()) or [dict(provider="unavailable", p=None, observed=None, line=None)]
            point = points.get((c["event_id"], c["model"], product), {})
            center = -q["line"] if product == "margin" and side == "HOME" else q["line"]
            final = final_map[c["event_id"], q["settlement"]]
            out.append(
                dict(
                    league=report["league"].upper(),
                    event=c["event_id"],
                    market="spread" if product == "margin" else product,
                    slate=report.get("slate") or row["start"][:10],
                    side=side.lower(),
                    line=q["line"],
                    phase=report["phase"],
                    scope="unregistered research",
                    settlement=q["settlement"],
                    vintage=D.digest(
                        [q["provider"], q["source_sha256"], q["retrieved"]]
                    ),
                    decision_cutoff=report["created_at_utc"],
                    frozen=report["created_at_utc"],
                    start=row["start"],
                    model=c["model"],
                    p=probs["win"] / decisive,
                    grade={"win": "W", "loss": "L", "push": "P"}[c["grade"]],
                    point=point.get("forecast_mean"),
                    actual=point.get("actual"),
                    line_center=center,
                    forecast_sha256=report["parent_card_sha256"],
                    result_sha256=c["result_sha256"],
                    result_observed=final["observed"],
                    final_status=final.get("final_status", "UNSPECIFIED_LEGACY"),
                    market_input=row.get("market_input") if c["model"] == row["model_id"] else None,
                    **({"cohort": row["cohort"]} if row.get("cohort") else {}),
                    external=comparisons[0],
                    **({"additional_external": comparisons[1:]} if len(comparisons) > 1 else {}),
                    # Older exports have no independent input-cutoff/writer binding.
                    native_cutoff=report.get("parent_input_cutoff_utc"),
                    native_writer=report.get("parent_writer_utc"),
                    contract_review_writer=report["created_at_utc"],
                    contract_scenario=block is not graded,
                    home=row.get("home"), away=row.get("away"),
                    original_quote=q,
                    quote_group=[v for k,v in quotes.items() if k[:6] == digest_quote(q)[:6]
                                 and (v["line"] == q["line"] or (product == "margin" and v["line"] == -q["line"]))],
                    price=paired_price(q, quotes),
                )
            )
        for scenario in block["scenarios"]:
            collect(scenario["grades"])

    collect(graded)
    return out

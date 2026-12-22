"""Research-only views of stored native draws. No sampling, pricing fallback or issuance."""
from hashlib import sha256
from html import escape
import json
import math
from pathlib import Path
import re
from zipfile import BadZipFile

import numpy as np

from models.common import discrete_research as D
from pipelines.cards.rolling_rows import digest_quote, paired_price, quote_labels_compatible
from pipelines.cards.forecast_review import cbb_products, score_contract
from scripts.card_admission import AdmissionError
from scripts.card_market_directions import _validate_snapshot
from scripts.card_cutoff_evidence import admitted_snapshots


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def bound_file(root, rel, hashes):
    p = (root / rel).resolve()
    require(p.is_relative_to(root.resolve()) and rel in hashes, "DRAW_FILE_NOT_IN_STAGE")
    require(sha256(p.read_bytes()).hexdigest() == hashes[rel], "DRAW_FILE_HASH_MISMATCH")
    return p


def samples(league, row, receipt, root, hashes, cutoff):
    """Admit only documented native encodings. Winner arrays never carry score units."""
    sim = row.get("simulation") or {}
    event = row["event_id"]
    require(re.fullmatch(r"[A-Za-z0-9:_-]+", event), "UNSAFE_EVENT_ID")
    if league == "cbb" and sim.get("file"):
        name = event.removeprefix("CBB:") + ".npz"
        require(event.startswith("CBB:") and name == sim["file"] and sim["rng"] == "numpy.PCG64"
                and row["settlement"] == "FULL_GAME_INCLUDING_OVERTIME", "CBB_DRAW_IDENTITY")
        rootdir = Path(receipt["card"]).parent
        rel = (rootdir / name).as_posix()
        require(hashes.get(rel) == sim["sha256"], "PARENT_DRAW_HASH_MISMATCH")
        verification = json.loads(bound_file(root, "verification.json", hashes).read_bytes())
        require(verification["status"] == "PASS" and verification["card_sha256"] == receipt["card_sha256"]
                and verification["paired_draws_replayed"] == receipt["retained_paired_draws_verified"]
                and verification["forecasts_replayed"] == len(receipt["verified_event_ids"]), "CBB_REPLAY_REQUIRED")
        with np.load(bound_file(root, rel, hashes), allow_pickle=False) as archive:
            home, away = archive["home"], archive["away"]
        require(home.shape == away.shape and home.ndim == 1 and home.dtype == away.dtype
                and sha256(np.column_stack((home, away)).tobytes()).hexdigest() == sim["packed_pair_sha256"],
                "PAIR_HASH_MISMATCH")
        return home, away, sim["n"], sim["seed"], sim["rng"], row["settlement"], {rel: hashes[rel]}
    joint = sim.get("joint_scores")
    if league not in {"mls", "nfl"} or not joint:
        raise ValueError("NO_COMPATIBLE_RETAINED_SCORE_DRAWS")
    from pipelines.cards.semantic_identity import validate_numeric_parent
    identity = validate_numeric_parent(row, league=league, cutoff=cutoff)
    folder = Path(receipt["card"]).parent / "draws" / (event.replace(":", "_") + ".semantic-v2")
    links = {}

    def array(key):
        rel = (folder / (key + ".npy")).as_posix()
        arr = np.load(bound_file(root, rel, hashes), allow_pickle=False)
        require(sha256(arr.tobytes()).hexdigest() == sim["draw_sha256"][key], "PARENT_DRAW_HASH_MISMATCH")
        links[rel] = hashes[rel]
        return arr

    if league == "mls":
        require(joint == identity["engine"] == "INDEPENDENT_POISSON_REGULATION"
                and sim["seed"] == int(identity["identity_sha256"][:16], 16)
                and sim["count"] == identity["draw_count"], "MLS_DRAW_IDENTITY")
        return (array("home_goals"), array("away_goals"), sim["count"], sim["seed"],
                identity["engine"], "REGULATION_90_STOPPAGE", links)
    require(isinstance(joint, dict) and joint["distribution"] == "OUTCOME_ALIGNED_FINAL_SCORE_KERNEL_V2"
            and joint["target"] == "FINAL_SCORE_INCLUDING_OVERTIME" and row["diagnostics"]["selected_arm"] == "combined"
            and identity["engine"] == "NFL_BINARY_AND_COMBINED_JOINT_KERNEL"
            and joint["seed"] == int(D.digest(dict(identity=identity["identity_sha256"],
                                                   distribution=joint["distribution"], n=joint["n"]))[:16],16)
            and joint["n"] == identity["draw_count"] and joint["sha256"] == sim["draw_sha256"]["score_draws"],
            "NFL_COMBINED_DRAW_IDENTITY")
    scores = array("score_draws")
    require(scores.ndim == 2 and scores.shape[1] == 2, "NFL_SCORE_SHAPE")
    # The sampler admits ties; a postseason no-tie contract is not equivalent.
    return scores[:, 0], scores[:, 1], joint["n"], joint["seed"], joint["distribution"], "FULL_GAME_OT_REGULAR", links


def settlement(values, threshold, sign):
    delta = sign * (values - threshold)
    w, p, l = (int(np.count_nonzero(mask)) for mask in (delta > 0, delta == 0, delta < 0))
    n = len(values)
    if n == 0 or w + p + l != n:
        raise AdmissionError("DRAW_SETTLEMENT_COUNT")
    return dict(win=w, push=p, loss=l, p_win=w/n, p_push=p/n, p_loss=l/n,
                p_decisive=w/(w+l) if w+l else None)


def native_law_checks(league, row, review, home, away):
    """Only CBB's saved residual PMFs and authenticated paired draws share this law."""
    if league != "cbb" or not review.get("products"):
        return []
    if review.get("parent_row_sha256") != D.digest(row) or review["products"] != cbb_products(row):
        raise AdmissionError("CBB_SAMPLE_LAW_PARENT_MISMATCH")
    if len(home) != len(away) or len(home) != row["simulation"]["n"]:
        raise AdmissionError("DRAW_SETTLEMENT_COUNT")
    n = len(home)
    # Two-sided Hoeffding bound with a union bound over win, push and loss per contract.
    tolerance = math.sqrt(math.log(6 / 1e-6) / (2 * n))
    values = {"margin": home - away, "total": home + away}
    checks = []
    for contract in review.get("contracts", []):
        q = contract["snapshot"]
        product = q["product"]
        if product not in values:
            continue
        _validate_snapshot(q, row, league)
        exact = score_contract(review["products"][product], q)
        side, line = q["side"], q["line"]
        sign = 1 if side in ("HOME", "OVER") else -1
        empirical = settlement(values[product], -sign * line if product == "margin" else line, sign)
        for state in ("win", "push", "loss"):
            if (exact[state] == 0 and empirical[state] or
                    abs(empirical["p_" + state] - exact[state]) > tolerance):
                raise AdmissionError(f"CBB_DRAW_LAW_DIVERGENCE:{row['event_id']}:{side}:{line}:{state}")
        decisive = exact["win"] + exact["loss"]
        flip = (exact["win"] - exact["loss"]) * (empirical["win"] - empirical["loss"]) < 0
        checks.append(dict(product=product, side=side, line=line, snapshot_sha256=D.digest(q),
                           law_decisive=exact["win"] / decisive if decisive else None,
                           sample_decisive=empirical["p_decisive"], law_push=exact["push"],
                           sample_push=empirical["p_push"], absolute_tolerance=tolerance,
                           status="FINITE_SAMPLE_SIDE_FLIP" if flip else "WITHIN_SAMPLING_BOUND"))
    return checks


def exact_lines(league, row, review, product, values, cutoff, scope, verified_snapshots):
    """Lines are evidence only. Distinct providers/vintages are never pooled."""
    quotes = {}
    ambiguous = set()
    for contract in review.get("contracts", []):
        q = contract["snapshot"]
        if D.digest(q) not in verified_snapshots:
            continue
        if q.get("product") != product or q.get("settlement") != scope or not q.get("observed"):
            continue
        _validate_snapshot(q, row, league)
        # Only affirmative same-cutoff provider evidence. Earlier fallback, retrieval-only
        # and closing observations do not establish an active price at this cutoff.
        if (D.stamp(q["observed"]) != D.stamp(cutoff) or D.stamp(q["retrieved"]) > D.stamp(cutoff)
                or q.get("clock_basis") == "RETRIEVAL_ONLY" or not quote_labels_compatible(q, "SAME_CUTOFF")
                or not float(q["line"] * 2).is_integer()):
            continue
        key = digest_quote(q)
        if key in quotes and quotes[key] != q:
            ambiguous.add(key)
        quotes[key] = q
    clean = {k: q for k, q in quotes.items() if k not in ambiguous}
    results = []
    for key, q in sorted(clean.items()):
        sign = 1 if q["side"] in {"HOME", "OVER"} else -1
        def threshold(line):
            return -sign * line if product == "margin" else line
        line = q["line"]
        result = settlement(values, threshold(line), sign)
        price = paired_price(q, clean)["p"]
        ladder = [dict(line=x, exact=x == line, **settlement(values, threshold(x), sign))
                  for x in (line-.5, line, line+.5) if product == "margin" or x >= 0]
        results.append(dict(side=q["side"], line=line, threshold=threshold(line), snapshot=q,
                            same_cutoff_no_vig_decisive=price, ladder=ladder, **result))
    return results


def _panel_quote(league, row, review, products, proofs, cutoff, scope):
    """A single provider, source, timestamp and threshold per displayed market."""
    sources = {}
    def add(q):
        key = (q["provider"], q["source_sha256"], q["observed"], q["retrieved"])
        group = sources.setdefault(key, {})
        product = q["product"]
        values = group.setdefault(product, {})
        if product == "margin":
            line = q["line"] if q["side"] == "HOME" else -q["line"]
            values.setdefault("home_line", set()).add(line)
        elif product == "total":
            values.setdefault("total", set()).add(q["line"])
        field = {"moneyline": {"HOME": "home_ml", "AWAY": "away_ml"},
                 "margin": {"HOME": "home_ats", "AWAY": "away_ats"},
                 "total": {"OVER": "over", "UNDER": "under"}}[product][q["side"]]
        if q.get("american_odds") is not None:
            values.setdefault(field, set()).add(q["american_odds"])

    for product in products.values():
        for item in product["contracts"]:
            add(item["snapshot"])  # already accepted by exact_lines
    for c in review.get("contracts", []):
        q = c["snapshot"]
        if (q.get("product") != "moneyline" or league == "mls" or D.digest(q) not in proofs
                or q.get("settlement") != scope or not q.get("observed")
                or (league == "nfl" and q.get("tie_policy") != "REFUND")):
            continue
        _validate_snapshot(q, row, league)
        if (D.stamp(q["observed"]) == D.stamp(cutoff) and D.stamp(q["retrieved"]) <= D.stamp(cutoff)
                and q.get("clock_basis") != "RETRIEVAL_ONLY" and quote_labels_compatible(q, "SAME_CUTOFF")):
            add(q)
    if len(sources) != 1:
        return {}
    (book, source, captured, _), groups = next(iter(sources.items()))
    fields = {}
    for values in groups.values():
        if all(len(v) == 1 for v in values.values()):
            fields.update({k: next(iter(v)) for k, v in values.items()})
    return dict(book=book, captured=captured, source_sha256=source, **fields) if fields else {}


def panel(league, row, review, card, receipt, root, hashes):
    cutoff = card.get("as_of_utc")
    base = dict(league=league, event=row["event_id"], away=row.get("away_team"), home=row.get("home_team"),
                model=row.get("model_id"), cutoff=cutoff, writer=card.get("generated_at_utc"),
                start=row["start_time_utc"], parent_card_sha256=receipt["card_sha256"],
                parent_row_sha256=D.digest(row), qualification="NO_PICK")
    if row["event_id"] not in receipt.get("verified_event_ids", []):
        disposition = next((item["disposition"] for item in receipt.get("fixture_dispositions", [])
                            if item["event_id"] == row["event_id"]), None)
        return dict(base, status="NO_VERIFIED_FORECAST",
                    reason=disposition or (row.get("reason") if row.get("evaluated_at_utc") else None)
                    or "STAGE_DID_NOT_VERIFY_EVENT")
    def finite(value):
        return value if type(value) in (float, int) and math.isfinite(value) else None

    home_margin = finite(row.get("home_margin")) if league == "cbb" else None
    if league != "cbb":
        margin = finite(row.get("projected_margin"))
        side = row.get("model_winner")
        if margin is not None and side in (row.get("home_team"),row.get("away_team")) and side:
            home_margin = margin if side == row["home_team"] else -margin
    base["point_estimates"] = dict(home_margin=home_margin, total=finite(row.get(
        "total" if league == "cbb" else "projected_total")))
    points = any(v is not None for v in base["point_estimates"].values())
    try:
        require(base["model"] and D.stamp(cutoff) <= D.stamp(base["writer"]) < D.stamp(base["start"]),
                "PREGAME_MODEL_OR_CLOCK_REQUIRED")
        home, away, n, seed, version, scope, files = samples(league, row, receipt, root, hashes, cutoff)
        require(type(n) is int and 0 < n <= 1_000_000 and type(seed) is int and seed >= 0,
                "DRAW_COUNT_OR_SEED_INVALID")
        if any(a.shape != (n,) for a in (home, away)):
            raise AdmissionError("DRAW_SETTLEMENT_COUNT")
        require(all(a.dtype.kind in "iu" and a.min() >= 0 and a.max() <= 2**30
                    for a in (home, away)), "INVALID_SCORE_ARRAY")
        h, a = home.astype("int64"), away.astype("int64")
        proofs = admitted_snapshots(root, hashes, row["event_id"], base["parent_row_sha256"], cutoff,
                                    review.get("contracts", []))
        products = {}
        for product, values in (("margin", h-a), ("total", h+a)):
            q = np.quantile(values, [.025,.10,.25,.50,.75,.90,.975], method="inverted_cdf").tolist()
            products[product] = dict(median=q[3], central_50=[q[2],q[4]], central_80=[q[1],q[5]],
                                     central_95=[q[0],q[6]], contracts=exact_lines(
                                         league, row, review, product, values, cutoff, scope, proofs))
        checks = native_law_checks(league, row, review, h, a)
    except AdmissionError:
        raise
    except (ValueError, KeyError, TypeError, OSError, EOFError, BadZipFile) as exc:
        return dict(base, status="POINT_ONLY" if points else "NO_SCORE_PROJECTION", reason=str(exc))

    # Rendering errors must fail readback rather than recategorizing verified forecasts.
    from scripts.slate_panels import bundle
    quote = _panel_quote(league, row, review, products, proofs, cutoff, scope)
    return dict(base, status="VERIFIED_SCORE_DRAWS", seed=seed, version=version, count=n,
                quote=quote, visual=bundle(h, a, quote.get("home_line"), quote.get("total")),
                files=files, settlement=scope, products=products, contract_law_checks=checks)


def _zones(p):
    """One linear axis per product includes every accepted contract marker."""
    lines = sorted({c["threshold"] for c in p["contracts"]})
    lo, hi = min([*p["central_95"], *lines]), max([*p["central_95"], *lines])
    def x(value):
        return 150 if hi == lo else 10 + 280*(value-lo)/(hi-lo)
    parts = ['<svg viewBox="0 0 300 46" role="img" aria-label="Outcome ranges and cutoff markers">']
    for level, color, ht in ((95,"#cfdfec",12),(80,"#7ca9cb",9),(50,"#34698f",6)):
        a,b = map(x,p[f"central_{level}"])
        parts.append(f'<rect x="{a:.3f}" y="{22-ht}" width="{max(b-a,1):.3f}" height="{2*ht}" fill="{color}"/>')
    for v in lines:
        parts.append(f'<path d="M{x(v):.3f} 1 v41" stroke="#b04315" stroke-dasharray="3,2"><title>Cutoff threshold {v:g}</title></path>')
    parts.append(f'<circle cx="{x(p["median"]):.3f}" cy="22" r="4" fill="#152d42"/></svg>')
    return "".join(parts)


def panel_game(row, summary):
    game = dict(id=row["event"], league=row["league"].upper(), start=row["start"],
                home=row["home"], away=row["away"], quote=row.get("quote", {}),
                meta={"model": row.get("model"), "created": row.get("writer"),
                      "sha256": next(iter(row["files"].values())) if len(row.get("files", {})) == 1 else None},
                archive="POST_START" in str(row.get("reason")) or row["status"] == "POST_START",
                kind="Native pairs" if "visual" in row else row["status"],
                issues=[row["reason"]] if row.get("reason") else [],
                summary={label: summary[k] for k, label in (
                    ("model_favorite", "Model"), ("simulation_favorite", "Simulation"),
                    ("market_favorite", "Market"), ("spread_forecast", "Spread"),
                    ("total_forecast", "Total"), ("score_comparison", "Score")) if k in summary})
    if "visual" in row:
        game["visual"] = row["visual"]
    if row.get("cutoff") and row["status"] != "NO_VERIFIED_FORECAST" and not game["archive"]:
        try:
            cutoff, start = D.stamp(row["cutoff"]), D.stamp(row["start"])
            created = D.stamp(row["writer"]) if row.get("writer") else cutoff
        except ValueError:
            game["issues"].append("No verified clock for external comparisons")
        else:
            game["archive"] = created >= start
            if cutoff <= created < start:
                game["cutoff"] = row["cutoff"]
    return game


def render(day, rows, board=()):
    e = lambda v: escape(str(v))
    parts = ['<!DOCTYPE html><meta charset="utf-8"><meta name="viewport" content="width=device-width">',
             '<title>Verified score draws</title><style>body{font:16px/1.5 system-ui;max-width:74rem;margin:auto;padding:1rem;color:#203445}'
             '.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,20rem),1fr));gap:1rem}'
             'article{border-top:2px solid #ccd8df}svg{width:100%;max-width:28rem}th,td{text-align:right;padding:0 .4rem}'
             'small{overflow-wrap:anywhere}</style>',f'<h1>{e(day)} · Native simulation view</h1>',
             '<p>Research only · NO_PICK · 0.0 units. Zones are outcome ranges, not confidence intervals. '
             'Dark dot: median. Dashed marker: authenticated cutoff line on the score axis. '
             'Same-cutoff no-vig is conditional on a decisive result. Closing prices are retrospective only.</p>']
    from scripts.slate_panels import embed
    by_id = {(s["league"], s["event_id"]): s for s in board}
    games = [panel_game(r, by_id.get((r["league"], r["event"]), {})) for r in rows]
    parts.append(embed(games, day))
    for row in rows:
        parts.append(f'<article><h2>{e(row["league"].upper())} · {e(row["away"])} at {e(row["home"])}</h2>'
                     f'<small>{e(row["event"])} · {e(row["model"] or "Model unavailable")} · cutoff {e(row["cutoff"] or "unknown")}</small>')
        if row["status"] != "VERIFIED_SCORE_DRAWS":
            if "point_estimates" in row:
                est = row["point_estimates"]
                parts.append(f'<p>Home margin: {e(est["home_margin"] if est["home_margin"] is not None else "unavailable")} · '
                             f'Total: {e(est["total"] if est["total"] is not None else "unavailable")}</p>')
            parts.append(f'<p>{e(row["status"].replace("_"," "))}: {e(row["reason"])}. No score distribution shown.</p></article>')
            continue
        parts.append(f'<p>{row["count"]:,} stored score pairs · {e(row["version"])} · seed {row["seed"]} · {e(row["settlement"])}</p><div class="pair">')
        for check in row.get("contract_law_checks", []):
            if check["status"] == "FINITE_SAMPLE_SIDE_FLIP":
                parts.append(f'<p>Finite sample changes side at {e(check["side"])} {check["line"]:g}. '
                             f'Exact decisive {check["law_decisive"]:.2%}, sample {check["sample_decisive"]:.2%}. '
                             'The exact distribution drives the displayed direction.</p>')
        for product, p in row["products"].items():
            title = "Home margin (home − away)" if product == "margin" else "Total (home + away)"
            parts.append(f'<section><h3>{title}</h3>{_zones(p)}<b>Median {p["median"]:g}</b><p>'
                         + " · ".join(f'{n}%: {p[f"central_{n}"][0]:g} to {p[f"central_{n}"][1]:g}' for n in (50,80,95)) + '</p>')
            if not p["contracts"]:
                parts.append('<p>No authenticated same-cutoff line. Settlement and ladder unavailable.</p>')
            for c in p["contracts"]:
                price = c["same_cutoff_no_vig_decisive"]
                model = c["p_decisive"]
                fmt = lambda x: "Unavailable" if x is None else f"{x:.2%}"
                source = c["snapshot"]
                parts.append(f'<h4>{e(c["side"])} {c["line"]:g} · {e(source["provider"])}</h4>'
                             f'<p>Odds: {e(source.get("american_odds"))} · observed {e(source["observed"])}</p>'
                             '<svg viewBox="0 0 100 5" role="img" aria-label="Win, push and loss shares">')
                offset = 0
                for key, color in (("win","#2e7163"),("push","#bb9d52"),("loss","#927481")):
                    width = 100*c["p_"+key]
                    parts.append(f'<rect x="{offset:.4f}" width="{width:.4f}" height="5" fill="{color}"><title>{key}: {c[key]}</title></rect>')
                    offset += width
                parts.append('</svg><p>' + ' · '.join(f'{k.title()} {c[k]:,} ({c["p_"+k]:.2%})'
                                                      for k in ("win","push","loss")) + '</p>'
                             f'<p>Decisive model {fmt(model)} · same-cutoff no-vig {fmt(price)}</p>'
                             '<table><caption>Same draws at adjacent lines</caption><tr><th>Line</th><th>Win</th><th>Push</th><th>Loss</th></tr>')
                for r in c["ladder"]:
                    label = "cutoff" if r["exact"] else "hypothetical"
                    parts.append(f'<tr><td>{r["line"]:g} ({label})</td><td>{r["p_win"]:.2%}</td><td>{r["p_push"]:.2%}</td><td>{r["p_loss"]:.2%}</td></tr>')
                parts.append('</table>')
            parts.append('</section>')
        parts.append('</div></article>')
    return ''.join(parts)+'\n'

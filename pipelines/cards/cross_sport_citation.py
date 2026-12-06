"""Human-readable source and population notes to accompany the two weekly CSVs."""


def source_notes(report):
    audit = report["nfl_denominator_audit"]
    markets = audit["market_counts"]
    brier = report["retrospective_probability_check"]["paired_uncertainty"]["overall"]
    def display(value, fmt="d"):
        return "not estimable" if value is None else format(value, fmt)
    interval = brier["interval95"]
    bounds = ("not estimable" if interval is None else
              f"{interval[0]:+.5f} to {interval[1]:+.5f}")
    winner, spread, total = (markets[m] for m in ("moneyline", "spread", "total"))
    entries = report["archive_sources"].get("AUTHENTICATED_CUTOFF_WINNER", 0)
    pairs = report["primary"]["admitted_rows"]
    quote_note = ("No qualifying pair: pooled CLV, its SE and the market-structure "
                  "filter effect are not estimable." if not pairs else
                  "See summary.json for the fit and filter statuses; a qualifying pair alone does not establish an estimable effect.")
    artifacts = report["artifacts"]
    return f"""# Source notes for this weekly scorecard

Use the daily card for a matchup and the weekly scorecard for historical performance on a named population. Neither a simulation count nor a historical average is a recommendation.

## NFL: which denominator?

The native 2023–25 regular-season QB replay contains {audit["unique_games"]:,} games. Moneyline binary scoring: {display(winner["binary_model_market_scored_n"])} decisive outcomes. Tied finals excluded: {display(winner["observed_tied_final_n"])}. On the spread, {display(spread["arithmetic_line_equal_n"])} margins landed exactly on the recorded spread and {display(spread["arithmetic_line_non_equal_n"])} did not. For totals, the corresponding counts are {display(total["arithmetic_line_equal_n"])} and {display(total["arithmetic_line_non_equal_n"])}. Point errors retain exact-line games.

In evaluation.csv, `push_recorded` means equality against the recorded number for an applicable NFL spread or total in this replay; false means a known non-match, blank means unavailable or inapplicable. It is not used as a moneyline tie flag. `push_verified` refers to a verified operator settlement; blank means unknown. No refund or loss can be inferred from that blank. RinkMath’s separate Elo replay has no verified row-by-row crosswalk to this population.

## Paired probability result (retrospective)

Native minus published consensus Brier: **{display(brier["delta_brier"], "+.5f")}** on {brier["events"]:,} decisive games, one prespecified home-winner control per game. Both forecasts are scored against the same home outcome. Positive favors consensus. SE clustered by {brier["pacific_slates"]:,} Pacific slates: **{display(brier["slate_cluster_se"], ".5f")}**; **descriptive 95% interval: {bounds}**. This is not a confirmatory test. Clustering allows within-slate dependence; it does not remove repeated-team or cross-slate dependence. The estimate does not establish a betting edge, general market efficiency or a price at the model cutoff.

## Which prices qualify?

| Source | What may be cited | What it cannot authenticate on its own |
|---|---|---|
| [Bet Better / Edward Glush](https://doi.org/10.17632/5mygfmbjsj.1), CC BY 4.0 | Retrospective consensus: probabilities normalized by book, then averaged. The [NBA study](https://betbetter.world/studies/nba-back-to-backs-2021-2026) reports about 30 minutes before tip. | An observed, executable price for the same book, contract and exact model cutoff. Do not assign this clock to all leagues. |
| [nflverse / nfldata](https://github.com/nflverse/nfldata), CC BY 4.0 | NFL final scores and recorded lines used in the 816-game replay. | No verified book, quote vintage or operator refund receipt. |
| [Odds-API.io / Outlier AS](https://odds-api.io/historical-odds-api), CC BY 4.0 sample | Published DraftKings reference for the separate NBA point-error cohort. | A published closing reference is not an original entry price. This is a different provider from The Odds API. |
| [The Odds API](https://the-odds-api.com/historical-odds-data/) | Historical snapshots require a paid plan; free-plan collection is forward only. A prior snapshot is timestamped at its actual vintage. | A model-time entry or a true close without the corresponding receipts. Keep the last available pregame poll in the cutoff-proxy stratum (`PRESTART_PROXY`) until independently verified. |
| [Olivier Vignez](https://huggingface.co/datasets/oliviersportsdata/US-Sports-Master-Historical-Closing-Odds) | Only the sample was publicly accessible. No Vignez rows enter this comparison. | The original, same-cutoff quote for these model decisions. |

Archived sporting-winner forecasts with a displayed price pair but **no independently established bookmaker settlement terms**: **{report["archive_sources"].get("SPORTING_WINNER_AND_DISPLAYED_PRICE_ONLY", 0):,}**. These rows retain model-only winner error and a normalized share of the two displayed offers. They supply no matched contract Brier, settlement, or CLV.

Authenticated same-cutoff winner observations: **{entries:,}**. Authenticated same-book entry-to-close contract rows: **{pairs:,}**. These are separate admission counts. Historical prices exist even when no row meets the evidence standard. {quote_note} Only selected-side closing minus cutoff no-vig movement for the same book, side, line and settlement terms enters CLV; model-price differences and proxies stay separate.

CSV SHA-256: `evaluation.csv` {artifacts["evaluation.csv"]["sha256"]}; `scorecard.csv` {artifacts["scorecard.csv"]["sha256"]}.
"""

# Pregame odds without a provider key

The Daily Card already saves two sets of public price pages. The refresh exports
the two sets together in `keyfree-quotes/`. This adds no requests, credentials,
polling, subscriptions or changes to schedules. The upstream schedule and public
page collectors still require connectivity and source access. They can fail.

## Read the files

* Start with `summary.json`. Without that receipt the export is incomplete.
  The denominator is the union of the two captured pregame schedules. Check
  both schedule completeness flags before interpreting it.
* `coverage.csv` lists every observed fixture and each full-game market. A zero
  in a book count means missing coverage. The price is unknown. A game is
  counted as fully covered when at least one book per market can be compared
  across both snapshots. The books can differ between markets.
* `prices.csv` is the side-level feed. American odds are the quoted prices.
  No-vig probabilities divide each implied probability by the sum across
  the complete set, conditional on a decisive result. MLS moneylines include
  the draw. Spread signs follow the named side. A pick’em is zero. Moneyline
  line fields are blank. Total lines stay identical for Over and Under.
  The difference is 100 times refresh minus initial probability in percentage
  points. Changed lines have no probability difference.
* `observations.json` preserves full page attribution, both clocks, operator,
  bookmaker lines (home sign for spreads), individual sides and disagreements.
  Use the event ID, market and operator to look up a price. Repeated copies
  from different publishers count once. Different lines or prices for one
  operator within a pass hold the comparison. The pages may have updated
  at different times. Agreement does not certify a price.

A two-pass comparison requires the same execution, attempt, revision, game,
team orientation, start, period, publisher, publisher event and sportsbook.
Both observations must precede scheduled start. The second must come after
the initial build. Neither an opening claim nor an in-play or partial quote
can fill a missing side. The displayed publisher is the alphabetically first
shared source among agreeing copies. Disagreements are never averaged.

## Reproduce offline

Use a matching checkout with the original parser versions. Extract both
digest-verified Actions artifacts into separate directories named `initial`
and `refresh`. Give the exporter a fresh output directory.

```sh
python -m scripts.source_keyfree_quotes --initial initial --refresh refresh --output replay
python -m scripts.source_keyfree_quotes --initial initial --refresh refresh --output replay --verify
```

Verification rebuilds all four files from the schedule and source bytes and
checks exact equality. Invalid input or inconsistent execution identity stops
the export. The dashboard records an isolated `keyfree-hold.json` on an input
failure. A missing refresh cannot silently reuse yesterday's prices.

## Limits

A retrieval clock only establishes when the page was read. A blank price
clock means the publisher supplied no usable update time. Neither observation
establishes a decision price, a close, quote size, a fill, order flow or CLV.
A same-line change is a change in two displayed quotes, with no inference about
the path between them. These records stay out of models, grading, qualification,
the prospective ledger and selection. Issue #173 remains open.

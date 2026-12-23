# Track D diagnostic sandbox

Run from the repository root with the numerical research dependencies installed.

```sh
python3 -m unittest discover -s research/accuracy_v2/track_d -t . -v
python3 -m research.accuracy_v2.track_d
```

The existing research-tests workflow discovers this package on pushes and pull requests.
There is no scheduler, live connection, order submission, promotion, registry write or
import from the production card. RED/HOLD, NO_PICK, ACTION_OFF, 0 units and overlay off.
The CLI checks the pinned PR207 export. It emits diagnostic output to stdout only.

* evidence.align takes explicit contract identities, called-side prices and canonical model side.
  Use the signed home handicap for both ATS sides. Binary probabilities exclude refunds.
  Under is complemented when comparing with Over. No replay across different thresholds.
  The 34 December 20 matched rows are cross-sectional. Repricing is not a new book tick.
  No time-series coefficient, Hedge update or e-value is inferred from CSV order.
* evidence.surface compares a weighted decisive basketball score distribution to a
  two-parameter normal fit. The result is sensitive to price precision and distribution
  assumptions. Mixed cases remain visible. Clock and source matching cannot authenticate
  an archive. receipt_window rejects a write completing at or after issue.
* book.KalshiOrderBookShadow replays unbatched orderbook frames. Route the entire
  subscription in sequence. A fresh validated snapshot for every affected ticker is
  required after a gap. Quote impact measures contemporaneous changes, without
  signed-trade or informed-flow claims. No frame supplies independent authentication.
  See https://docs.kalshi.com/websockets/orderbook-updates .
* ratings.walk_forward uses a joint Gaussian posterior for home minus away strength,
  a home effect and a rounded margin distribution. Price moneyline at zero and spread
  at its own handicap. Scoring needs distinct settled training events and held-out
  finals, a predeclared scale specification, both pre-issue prices and a frozen
  incumbent per contract. A caller-supplied digest is a binding, never certification.
  Never expand summary rows into pseudo-games.
* controls.grid_search_tau reports training gain only. No confidence interval on gain
  is interpreted as threshold uncertainty. The 12 pp quarantine is inclusive. Value
  of information ranks data collection only. All five OOS gates stay intact. e-LOND
  is descriptive only. No qualification or new NFL single-look observation is recorded.

Keep the December 21 evaluation closed until each upstream requirement is verified.
No retroactive capture, fresh fit on holdout outcomes, replacement of an original forecast
or change to an incumbent is supported. Live quotes require independent receipt and
source verification outside this sandbox. The frozen replay and synthetic tests
provide zero prospective observations.

## Historical sources and readback

The CLI also checks two immutable archives. Each update needs a separately reviewed
epoch. No December 21 final is read. The comparison fields at the top level are the
34 PR207 totals. The nested NFL values are for the 368-game moneyline cohort only.

* NFL. Join the QB out-of-fold file and nflverse regular-season prices on game ID.
  Validate home margin and total. The single tied final GB at DAL is excluded under
  the paired binary convention. For the other 815 games use away probability,
  two-sided **power** de-vig and the away outcome. The subset is 4 to under 12 pp,
  including 104 at 9 to under 12 pp. The archive pins come from the readback cited
  in research/council_baseline/README.md. No decision or settlement clock is imputed.
* CBB. cbb_reference.csv contains the outcome-free subset of the December 20
  CBB-Pregame-33.csv reconstruction matched to CBB-Pace-Efficiency.csv.
  Source and epoch identify the historical box data. Each row includes five
  preceding game IDs per team, the draw digest and counts from the late/evidence
  snapshot of Dec20-Recovery-Evidence.zip. On integer totals remove push mass
  before comparing with the stored conditional probability. Two historical pools
  remain distinct from the 31 hosted runs. The full source digests are in archive.py.
  The earlier source time does not prove the incumbent consumed those features.
* Feed. Use replay_receipt for sealed offline bytes. It requires a digest, explicit
  kalshi.ws.v2.unbatched schema, freshness limit and completed write strictly
  before issue. The lower-level apply routine tests decoded frames in isolation.
  Neither interface certifies price availability or can operate a live connection.

The CLI always reports the prospective evaluation as blocked for this epoch.
Training on these records would not establish a pregame freeze. No live data are
acquired and no already settled slate can receive retroactive prospective credit.

# MDA-01 — Mandatory Open-Web Missing-Data Acquisition (Canonical)

**Status:** Canonical policy — adopted for all nine forecasting tracks  
**Scope:** NFL, CFB, MLB, NBA, WNBA, NHL, MLS, plus cross-sport and council review tracks  
**Governance:** RED/HOLD · NO_PICK · ACTION_OFF · Market overlay OFF · 0 official units  
**Merge authorization:** Withheld — do not merge or promote without explicit authorization  

---

## 1. Sourcing requirement — open web, all accessible sources

When a required forecasting input is missing, incomplete, stale, or unverified, the system must attempt acquisition through **all accessible online sources** before classifying the affected product as incomplete.

There is **no privileged source list**. Preferred source catalogs are **starting points only**, never exclusions. Acquisition must continue across additional accessible sources until:

- The input is obtained and authenticated, or
- Every accessible source for that input category has been attempted and exhausted within the authorized pregame acquisition window.

Accessible sources include, without limitation:
- Official league and team websites and APIs
- Credentialed sports reporters and team-affiliated media
- Public statistics and reference sites (KenPom, Bart Torvik, NCAA, ESPN, CollegeFootballData, Basketball Reference, NBA Stats, Dunks & Threes EPM, MoneyPuck, Natural Stat Trick, FBref, etc.)
- Sportsbook listings, Novig, Pinnacle, and timestamped odds aggregators
- Independent schedule and fixture identity providers
- Any other publicly reachable website or permitted API

**Search beyond existing catalogs whenever required inputs remain missing.**

---

## 2. Mandatory acquisition workflow

1. **Detect** the missing model input.
2. **Search** all accessible online resources for that input category.
3. **Extract** available data from each source.
4. **Cross-reference** values across sources; flag conflicts.
5. **Authenticate** each source (URL, publication timestamp, retrieval timestamp, raw evidence hash).
6. **Validate** timestamps and canonical identities.
7. **Populate** the model input contract with sourced values and provenance.
8. **Execute** the eligible hosted forecast and simulations.
9. **If all sources fail**, retain the fixture with an explicit product-level HOLD and a documented acquisition attempt log (each source tried, result, and reason for failure).

A missing-data notification must trigger corrective acquisition rather than terminate the workflow.

---

## 3. Evidence authentication and conflict resolution

Every acquired value must carry:
- Source URL
- Publication timestamp
- Retrieval timestamp
- Raw evidence hash (SHA-256 of the retrieved bytes)
- Confidence classification (confirmed / projected / estimated)

When sources conflict:
- Prefer the source with the earliest publication timestamp that is still pre-event
- Cross-reference against a second independent source
- If unresolved, retain the conflict in the evidence log and mark the input as `CONFLICT_UNRESOLVED`
- Never silently select one value over another without documentation

---

## 4. Freshness validation and retry handling

- All timestamps must be timezone-aware and strictly pre-event (see B1 clock authentication)
- Stale inputs (past the input cutoff) must trigger re-acquisition
- Retry handling: on source failure, retry with backoff through alternative sources
- Do not declare acquisition exhausted until all relevant discovered and accessible sources have been attempted

---

## 5. Product-level recovery

- If acquisition succeeds, populate the input contract and resume the hosted forecasting pipeline
- Regenerate affected ML, ATS, totals, simulations, and council comparisons
- If acquisition fails across all sources, preserve the fixture with an explicit HOLD and documented acquisition failures
- Never fabricate inputs, bypass access restrictions, introduce post-event leakage, or override existing governance controls

---

## 6. Nine forecasting tracks covered

| Track | Missing-data triggers |
|---|---|
| NFL | QB availability, depth charts, rest, weather, market prices |
| CFB | Personnel, efficiency, depth charts, team reports |
| MLB | Starter confirmations, lineup state, odds, park factors |
| NBA | Player availability, rotations, EPM, pace |
| WNBA | Availability, lineup state, market lines |
| NHL | Starting goalies, rest, scoring metrics |
| MLS | Availability, xG, team reports |
| Cross-sport | Shared distribution inputs, joint probabilities |
| Council review | Benchmark comparisons, validation evidence |

---

## 7. First operational validation — High Point vs. LSU

The 150,000-draw research simulation remains provisional until the following inputs are acquired:

| Missing input | Required acquisition |
|---|---|
| Expected minutes | Recent player box scores and rotation patterns from all accessible sources |
| Current availability | Official team reports, credentialed reporters, independent sources |
| Market prices | Current ML, ATS, totals with exact prices from all accessible books |
| Historical dispersion | Historical forecasts and outcomes for calibration |
| Home-court advantage | Historical CBB evidence across accessible sources |
| Possession distribution | Historical pace and possession data |

---

## 8. Standing governance rule

**MDA-01** — Whenever a required forecasting input is missing, incomplete, stale, or unverified, automatically attempt acquisition through **all accessible online resources** before declaring the affected product unavailable.

Search, extract, cross-reference, authenticate, and retain evidence from every accessible source. Use secondary sources when primaries are unavailable, with explicit provenance and confidence classifications.

Missing-data detection must trigger corrective acquisition across all sources, not merely a notification.

Once sufficient inputs are verified, resume the authorized hosted forecasting pipeline and regenerate affected ML, ATS, totals, simulations, and council comparisons.

If acquisition remains unsuccessful across all accessible sources, preserve the fixture with an explicit HOLD and documented acquisition failures.

Never fabricate inputs, bypass access restrictions, introduce post-event leakage, or override existing governance controls.

---

This policy is a standing instruction. It does not yet represent a deployed repository rule or updated scheduled automation. No online acquisition or pipeline modification was executed in this turn. Do not merge or promote without explicit authorization. Preserve all existing governance controls.
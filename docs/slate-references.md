# External comparisons for pregame visuals

The display adapter reads an optional `data/visual_references/YYYY-MM-DD.json` for the Pacific slate date. Each file is an offline snapshot. No network lookup or price execution occurs. The adapter emits a SHA-256 of the whole file for render provenance. Retain each version alongside its source archive and the corresponding card for historical replay.

All rows are diagnostic. A declared source hash identifies the upstream bytes that an operator must retain. This reader checks the hash format and the supplied bindings. It cannot independently authenticate a provider, prove that a price could have been filled or certify a capture clock. Never send these rows to model inference, selection gates or registration. A screenshot with no provider receipt remains unavailable.

## Synthetic format example

The example uses fictitious data. The source digest represents the bytes `abc` for illustration. The home spread on the matching card must be −10.5.

```json
{
  "schema": "visual-references.v1",
  "day": "2026-12-21",
  "events": [
    {
      "league": "NFL",
      "id": "42",
      "start": "2026-12-22T01:15:00Z",
      "home": "Home",
      "away": "Away",
      "snapshots": [
        {
          "source": "Example",
          "kind": "model",
          "origin": "provider_archive",
          "source_sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
          "observed": "2026-12-21T22:10:00Z",
          "captured": "2026-12-21T22:11:00Z",
          "market": "ATS",
          "period": "full_including_ot",
          "settlement": "two_way_push_refund",
          "sides": [{"side": "away", "line": 10.5, "value": 0.56}]
        }
      ]
    }
  ]
}
```

## Binding rules

- Use one event per league and event ID. Both team names and scheduled start must match. Do not swap home and away at a neutral venue.
- Each event has one snapshot per provider, kind and market. Group its sides together. Store a new file version for a later snapshot. Duplicate eligible groups are withheld.
- Use `provider_api` or `provider_archive`. Record the provider observation and original capture in UTC, including seconds. Require observation ≤ capture ≤ cutoff and capture strictly before start. Preserve the original receipt even if a file is retrieved again later.
- Use `model` for probability conditional on a decisive outcome, `offer` for raw implied probability before normalization and `position` for a positive USD amount at the exact contract. Probabilities use units from zero to one. Offers must lie strictly between zero and one. For American odds +A convert with 100/(100+A). For −A use A/(100+A). A 51¢ contract paying $1 is 0.51.
- `ML` sides are `home` or `away` with null lines. For MLS use regulation plus stoppage time (`regulation_stoppage`) and `three_way` for ML with a distinct `draw` side. MLS ML models and prices require all three sides. A complete model distribution must sum to one. An offer set may have overround.
- For all other markets use `two_way_push_refund`. Non-MLS cards use `full_including_ot`, including applicable official extra periods. Regulation-only hockey, partial-game markets, split lines and mismatched settlement rules are unsupported.
- `ATS` lines use the signed handicap for the stated side, which reverses the home line for `away`. `OU` sides are `over` and `under`, both at the same total. Only a matching quoted line in the card's quote object qualifies. A projected margin or score sum cannot supply a probability.
- If evidence is missing or rejected, the renderer receives explicit issues. Never substitute the missing side, an alternate line, a raw team rating or a neutral 50% placeholder. The card's own forecast remains available independently.

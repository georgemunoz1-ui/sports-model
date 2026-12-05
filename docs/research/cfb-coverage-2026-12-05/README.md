# Division I football coverage audit

The denominator is every unique ESPN football event with at least one FBS or FCS member, assigned by Pacific kickoff date. The December 5 reconstruction used 138 FBS and 128 FCS member schedules, including regular season and postseason requests. The independent cfbfastR schedule contains exactly the same 55, 58 and 53 games with an FBS participant on these dates. The FCS-only count is based on the ESPN membership and team schedules. November 14 includes Virginia Lynchburg at FCS member Chicago State.

| Saturday | Scheduled | On first retained board | Simulated before first kickoff | Simulated before own kickoff | No native forecast recovered |
|---|---:|---:|---:|---:|---:|
| November 14 | 117 | 25 | 0 | 45 | 72 |
| November 21 | 116 | 25 | 0 | 0 | 116 |
| November 28 | 62 | 53 | 53 | 53 | 9 |

- **November 14.** The morning card reported a missing CFB package. The recovery ran at 9:35 a.m. Pacific, after the 9:00 opener. Nine missing FBS games had already started. The archived package proves why Auburn at Mississippi State was also excluded. Its exact cfbfastR input still showed 9:00 a.m. Pacific. The reconciled kickoff was 1:15 p.m. A 9:35 a.m. recovery therefore treated a future game as already started. The other 62 missing games fell outside its FBS-versus-FBS scope. The 46th recovery forecast was Ole Miss at Oklahoma, which moved to Sunday. Eight of the 45 matching Saturday events have revised kickoff times. All 45 forecasts precede both the original and revised kickoff.
- **November 21.** The archived morning card listed 25 games, all with a missing model package. Ninety-one scheduled games were absent from that board. The subsequent missing-forecast review supplies no original CFB simulations. Within the 116 games, 54 were FBS versus FBS, four were cross-subdivision and 58 were FCS versus FCS.
- **November 28.** The native stage issued all 53 FBS-versus-FBS simulations at 1:59 a.m. Pacific. Nine FCS games were absent from that model's scope. South Carolina at Clemson has a 10-minute kickoff revision; both times follow original issuance.

[Game-by-game audit](games.csv) records the original board disposition separately from later recovery, so an event may have more than one coverage issue. [Summary and source identities](summary.json) identify the archived source members by SHA-256. A simulation is counted where the original dated card records a model, issuance and binary draw count/hash. Independently replaying every historical draw was outside this audit. The retrospective census cannot establish what an unarchived runner knew before kickoff.

To reproduce, supply the original archives in their named paths, the retained December cfbfastR parquet, the included November 14 parquet, and the normalized census to `scripts/audit_november_cfb.py`. The compressed schedule-source receipts identify each underlying ESPN request. No historical forecasts were manufactured. Research only, 0 official units.

The source bytes that drove the Auburn exclusion match the original package receipt. [Pinned November 14 upstream file](https://raw.githubusercontent.com/sportsdataverse/cfbfastR-data/cc08568e005f554a3d819bf83d4f12b99ceed61b/schedules/parquet/cfb_schedules_2026.parquet)

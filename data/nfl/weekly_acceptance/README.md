# Weekly state replay sources

The two public repository Actions artifacts were recovered byte for byte
after the download API returned 404. The original digests are pinned in
docs/releases/2026-09-22-weekly-state/verification.json. Each file was split
in order at 3,072,000 bytes for transport, with a shorter last part.
Concatenate parts 000 through 006 in order and verify both SHA-256 digests
before unpacking. Only the checked-out verifier and model code are used.
The embedded code snapshots are archival evidence and must never be run.

| Prefix | Original artifact | ZIP SHA-256 | Manifest entries |
|---|---|---|---:|
| frozen | 10525312986 | 12babe78049b69d07e41dfd4568b36c9f0fe41d511d73dd796364f7a19b52074 | 51 |
| captured | 10536523716 | e3bb75c06ec7851879b95d15d49e8d3d8d3f11e7980dd315534e398478f548a8 | 10 |

Neither artifact is a current-week state or the August RJ-006 model run.

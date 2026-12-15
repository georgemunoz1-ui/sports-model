# RJ-006 · December 14, 2026 Pacific

The recovery check on f21b2342c47d5b191f009cc3b78a576654d216a5, run 49285327956 attempt 1, identified two overdue historical jobs. A separately archived August 11 Git bundle recovered the NFL evidence. The WNBA slot mapping remains unresolved. Existing health, forecast, deadline, registry and release decisions remain in force.

## Offline verification

Use Python 3.11+ and Git with the original owner-maintained sportsmodel_wnba_nfl_personnel_a411de6.bundle and adjacent SHA-256 file. The bundle contains historical project data beyond the recovered NFL subset. Keep it private. The helper uses only the pinned archive, reads Git objects without a checkout, treats serialized models as opaque bytes, and creates a fresh staging directory. No model execution is needed.

```bash
sha256sum -c sportsmodel_wnba_nfl_personnel_a411de6.bundle.sha256
python scripts/recover_rj006.py sportsmodel_wnba_nfl_personnel_a411de6.bundle scratch-rj006
cmp docs/releases/2026-12-14-rj006/receipt.json scratch-rj006/receipt.json
RJ006_STAGED=scratch-rj006/evidence python -B -m unittest discover -s tests -p test_p0p1_recover_rj006.py -v
```

All four tests passed with the archived data. The immutable run and source trees match the original fit commit f3cf5b1d53b4f54bb76c813055c3d79e49c1e9c0. The earlier 1d089d45 commit resolves in that history. All three August 27 audit fingerprints matched. The checks matched all nine v2 run files, the v1 invalidation with both rejected parent hashes, and the original nflverse schedule and eleven seasonal PBP files. The historical input licenses and citation details are in SOURCE_MANIFEST.json. The receipt lists extracted files only. It does not attest current code or retrospective model performance.

## Remaining integration

Review the immutable v2 directory, the v1 invalidation and bound parents, and the source directory against the destination on the protected branch. Retain files through the approved durable archive process and verify exact readback before recording a successor recovery entry. Do not overwrite the active model tree or activate a historical registry, runner or paper policy. Update active registry entries and prospective workflow separately under current controls. Verify the unchanged health gate on the reviewed revision. This recovery makes no new progress claim on the registered counters and grants no model or action authority.

## Pinned archive check

After recovery, run these commands in a protected archive job using its real GitHub Actions identity.
Use a fresh private output directory. The module has no network or registry writer.

```bash
python -m scripts.rj006_readback prepare scratch-rj006 private-rj006
```

This compares every file to the independently pinned December 14 receipt, then packages
exactly the receipt and 46 evidence files using the existing CI bundle protocol.
The CI identity describes the packaging operation. The receipt identifies the
original historical source. Keep the private archive and Git bundle out of Git.

An authorized storage operator can use the approved adapter described in
[CI archive and storage](../../CI_STORAGE_ARCHIVE.md) to retain the verified ZIP.
Keep the pre-upload SHA-256 with the job evidence. In the same job, after a
separate download of the retained object, verify the returned bytes.

```bash
python -m scripts.rj006_readback verify "$DOWNLOADED_ZIP" "$PRE_UPLOAD_SHA256"
```

The command compares the archive digest, checksums, exact file census, original
file pins, run and attempt. A local file comparison alone cannot establish remote
origin, destination or retention. Preserve the independent adapter receipt with
the object ID, destination, digest and retrieval time. A missing adapter or
unverified readback leaves the restoration blocked. No command here advances
the recovery counters, activates a model or grants release clearance.

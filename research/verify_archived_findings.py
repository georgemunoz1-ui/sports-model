"""Verify historical acceptance sources alongside their retained evidence in the live checkout."""
import argparse
import json
from pathlib import Path

from research.finding_evidence import _json_ref, _ref, validate_packet


# The October acceptance test allowed an NBA card without availability inputs.
# Preserve its original source for those packets while the current test enforces the revised contract.
OCTOBER_BLIND_TEST = {
    "path": "tests/test_blind_conformance.py",
    "sha256": "12c38aa71d09e116ff8d1c858263ad74aacb1bbf007e68c119d45995e22f1268",
}
RETAINED_BLIND_TEST = "docs/releases/2026-10-24-remaining-prs/acceptance/blind-conformance-source.py.txt"


def verify(packet_file, live_root, archive_root):
    live, archive = Path(live_root).resolve(), Path(archive_root).resolve()
    if (live / packet_file).read_bytes() != (archive / packet_file).read_bytes():
        raise ValueError("HISTORICAL_PACKET_CHANGED")
    packets = json.loads((live / packet_file).read_text())
    results = []
    for packet in packets:
        # Verify the tests against the original source bytes and all original evidence.
        results.append(validate_packet(packet, root=archive))
        # Current copies of the evidence, receipt and logs must also retain their hashes.
        for ref in packet["evidence"]:
            if ref == OCTOBER_BLIND_TEST:
                _ref(live, {"path": RETAINED_BLIND_TEST, "sha256": ref["sha256"]})
                if (live / RETAINED_BLIND_TEST).read_bytes() != (archive / ref["path"]).read_bytes():
                    raise ValueError("RETAINED_OCTOBER_TEST_DIFFERS_FROM_ARCHIVE")
            else:
                _ref(live, ref)
        receipt = _json_ref(live, packet["acceptance_test"]["execution_receipt"])
        _ref(live, receipt["log"])
        if receipt.get("junit"):
            _ref(live, receipt["junit"])
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packet", type=Path)
    parser.add_argument("--archive-root", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.packet, Path.cwd(), args.archive_root), indent=2))

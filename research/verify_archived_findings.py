"""Verify historical acceptance sources alongside their retained evidence in the live checkout."""
import argparse
import json
from pathlib import Path

from research.finding_evidence import _json_ref, _ref, validate_packet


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

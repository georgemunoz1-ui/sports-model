#!/usr/bin/env bash
# Restore only the verified July and August Git objects into a caller-owned directory.
set -euo pipefail
target=${1:?supply an empty destination for the read-only source checkout}
pin=ca4a5216f58cd9c28eee478f2d85c3966c98a963
if [[ -e "$target" ]]; then
  test "$(git -C "$target" rev-parse --show-toplevel)" = "$(cd "$target" && pwd -P)"
  test "$(git -C "$target" rev-parse HEAD)" = "$pin"
  exit 0
fi
mkdir -p "$(dirname "$target")"
stage=$(mktemp -d "$(dirname "$target")/pitch-archive.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
git -C "$stage" init -q
git -C "$stage" remote add origin https://github.com/lancebroz/mlb-pitcher-data.git
git -C "$stage" fetch -q --filter=blob:none --depth=1 origin "$pin"
git -C "$stage" sparse-checkout init --no-cone
git -C "$stage" sparse-checkout set '/data/raw/2026/daily/2026-07*.parquet' '/data/raw/2026/daily/2026-08*.parquet'
git -C "$stage" checkout -q --detach "$pin"
mv -T "$stage" "$target"

#!/usr/bin/env bash
# Runs cangen on every DBC in opendbc (pinned), a public collection of
# interface definitions from real cars. Needs: git, cc, python3 + cantools.
set -euo pipefail
cd "$(dirname "$0")/.."
rev=6f7861aff100b03f8df9ff39f34c5cc4b8c30502
corpus=${OPENDBC:-target/opendbc}
if [ ! -d "$corpus" ]; then
  git init -q "$corpus"
  git -C "$corpus" fetch -q --depth 1 https://github.com/commaai/opendbc.git "$rev"
  git -C "$corpus" checkout -q FETCH_HEAD
fi
cargo build -q --release
mapfile -t files < <(find "$corpus" -name '*.dbc' | sort)
echo "== generated C vs. reference decoder"
target/release/cangen verify "${files[@]}" --frames "${FRAMES:-200}"
echo "== reference decoder vs. cantools"
python3 scripts/compare_cantools.py target/release/cangen 50 "${files[@]}" | tail -1
echo "== findings"
target/release/cangen check "${files[@]}" > target/corpus-findings.txt || true
grep -oE '(error|warning)\[[a-z-]+\]' target/corpus-findings.txt | sort | uniq -c | sort -rn

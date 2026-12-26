#!/usr/bin/env bash
set -uo pipefail
cd "$(dirname "$0")/.."
failed=() names=() jobs=() logs=$(mktemp -d)
trap 'rm -rf -- "$logs"' EXIT
run() { "${@:2}" >"$logs/$1" 2>&1 & jobs+=($!); names+=("$1"); }
run model node --test tests/model.test.cjs
run backend python3 -B -m unittest -q tests/test_backend.py
run panel python3 -B -m unittest -q tests/test_panel.py
run lint tests/lint-qml.sh
command -v omarchy >/dev/null && run manifest omarchy plugin validate .
for i in "${!jobs[@]}"; do
  if wait "${jobs[$i]}"; then echo "ok: ${names[$i]}"; else failed+=("${names[$i]}"); cat "$logs/${names[$i]}"; fi
done
if ((${#failed[@]})); then echo "FAILED: ${failed[*]}"; exit 1; fi
echo "all good"

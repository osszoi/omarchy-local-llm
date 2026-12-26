#!/usr/bin/env bash
# links the plugin into the omarchy shell, finds the engines and puts it on the bar.
# ./install.sh [folder Basalt was unpacked in]
set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
ID=eduardo.local-llm

command -v nvidia-smi >/dev/null || echo "no nvidia-smi here, graphics memory won't be shown"
"$ROOT/bin/local-llm" setup ${1:+--basalt "$1"}

mkdir -p "$HOME/.config/omarchy/plugins" "$HOME/.local/bin"
ln -sfn "$ROOT" "$HOME/.config/omarchy/plugins/$ID"
ln -sfn "$ROOT/bin/local-llm" "$HOME/.local/bin/local-llm"
omarchy-shell shell rescanPlugins >/dev/null 2>&1 || true
# the shell needs a moment to notice the new folder
for _ in 1 2 3 4 5; do
  sleep 1
  omarchy plugin enable "$ID" --section right 2>/dev/null && break
done
echo "done. if the bar doesn't show it run: omarchy restart shell"

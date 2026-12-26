#!/usr/bin/env bash
# qmllint against the real shell. what it says about bar/svc is noise, they are untyped on purpose
set -uo pipefail
cd "$(dirname "$0")/.."
LINT="${QMLLINT:-/usr/lib/qt6/bin/qmllint}"
SHELL_DIR="${OMARCHY_PATH:-/usr/share/omarchy}/shell"
[[ -x $LINT && -d $SHELL_DIR/Ui ]] || { echo "no qmllint or no Omarchy shell here, skipped"; exit 0; }
IMPORTS=$(mktemp -d)
trap 'rm -rf -- "$IMPORTS"' EXIT
mkdir "$IMPORTS/qs"
ln -s "$SHELL_DIR/Ui" "$SHELL_DIR/Commons" "$IMPORTS/qs/"
bad=$("$LINT" -I "$IMPORTS" -I /usr/lib/qt6/qml ./*.qml views/*.qml 2>&1 | grep -E '^(Warning|Error)' \
  | grep -v -i -e 'not found on type "QObject"' -e 'QProcess::ExitStatus' -e 'unqualified access' -e 'QQuickLoader::item')
if [[ -n $bad ]]; then echo "$bad"; exit 1; fi
echo "qml is clean"

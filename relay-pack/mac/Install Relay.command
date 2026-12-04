#!/bin/bash
# Double-click to install Relay. If macOS blocks it: System Settings > Privacy & Security > Open Anyway (macOS 15 and
# newer; right-click > Open on 13 and 14), or in Terminal run: bash install.sh (see README-mac.md).
cd "$(dirname "$0")" || exit 1
bash ./install.sh
status=$?
echo
read -r -p "Press Return to close this window. " _
exit $status

#!/bin/sh
cd "$(dirname "$0")" || exit 1
python3 -X utf8 scripts/workflow.py doctor --online
printf '\nPress Enter to close. '
read -r line

#!/usr/bin/env bash
# bootstrap.sh - set up the Jira backlog refiner in one step. Safe to run again at any time.
#
#   ./bootstrap.sh              check everything and SHOW what setup.yaml would change (writes nothing)
#   ./bootstrap.sh --apply      make the changes, then run the self-check
#
# Options:
#   --apply         write the changes (rules.yaml, jira_fields.yaml, pipeline/, REFERENCES.md, .gitignore)
#   --venv          create and use a .venv folder for the Python libraries (recommended on a laptop)
#   --skip-tests    do not run the tests first (they take about 30 seconds)
#   --python PATH   the Python to use (default: python3)
#
# Behind a package mirror? pip reads PIP_INDEX_URL, for example:
#   PIP_INDEX_URL=https://nexus.example.gov/repository/pypi/simple ./bootstrap.sh
#
# Exit code: the self-check's. 0 = no FAIL lines, 1 = something to fix (it says what), 2 = a setup problem.
set -euo pipefail

APPLY=""; VENV=""; TESTS="yes"; PY="python3"
while [ $# -gt 0 ]; do
  case "$1" in
    --apply) APPLY="--apply" ;;
    --venv) VENV="yes" ;;
    --skip-tests) TESTS="" ;;
    --python) shift; PY="${1:?--python needs a path}" ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    *) echo "Unknown option: $1 (try --help)"; exit 2 ;;
  esac
  shift
done

cd "$(dirname "$0")"
if [ -t 1 ]; then B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B=""; G=""; Y=""; R=""; N=""; fi
step() { echo; echo "${B}== $1 ==${N}"; }

step "1. Python"
if ! command -v "$PY" >/dev/null 2>&1; then echo "${R}$PY was not found. Install Python 3.9 or newer, or pass --python PATH.${N}"; exit 2; fi
if ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "${R}$("$PY" --version 2>&1) is too old. Python 3.9 or newer is needed.${N}"; exit 2
fi
if [ -n "$VENV" ]; then
  [ -d .venv ] || "$PY" -m venv .venv
  PY=".venv/bin/python"
fi
echo "${G}Using $("$PY" --version 2>&1) at $(command -v "$PY" || echo "$PY")${N}"

step "2. Libraries (PyYAML, openpyxl)"
if "$PY" -c 'import yaml, openpyxl' 2>/dev/null; then
  echo "${G}Already installed.${N}"
else
  "$PY" -m pip install -r requirements.txt
fi

if [ -n "$TESTS" ]; then
  step "3. Tests (made-up data only, nothing leaves this folder)"
  LOG="$(mktemp)"
  if "$PY" -m unittest discover -s tests -t . >"$LOG" 2>&1; then
    tail -3 "$LOG"; rm -f "$LOG"; echo "${G}All tests pass.${N}"
  else
    tail -25 "$LOG"; rm -f "$LOG"; echo "${R}The tests failed (above). Fix them before going on.${N}"; exit 2
  fi
fi

step "4. Bootstrap: copy the answers in setup.yaml to where they are needed"
set +e
"$PY" -m refiner bootstrap $APPLY
BOOT=$?
set -e
[ "$BOOT" -eq 0 ] || { echo "${R}Fix the problems above in setup.yaml, then run this again.${N}"; exit 2; }

step "5. Self-check"
set +e
"$PY" -m refiner doctor
DOCTOR=$?
set -e

echo
if [ -z "$APPLY" ]; then
  echo "${Y}Nothing was written. When the changes above look right: ./bootstrap.sh --apply${N}"
elif [ "$DOCTOR" -eq 0 ]; then
  echo "${G}Ready. Next: build a snapshot from real exports and check its shape (see RUNBOOK.md):${N}"
  echo "  $PY -m refiner doctor --snapshot snapshot.json"
else
  echo "${Y}Keep going: answer the FAIL lines in setup.yaml, then run ./bootstrap.sh --apply again.${N}"
fi
echo "Remember: the report runs every week, the working day before team refinement."
exit "$DOCTOR"

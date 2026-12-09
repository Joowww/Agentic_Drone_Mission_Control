#!/usr/bin/env bash
# Rebuild the project from versioned files only and run the reproducible test battery.
# Isolated: a NEW directory (clone + venv) outside the original checkout; the original .venv, the system Python
# and the 7.7 GB of gitignored historical artifacts are not used. Network: only `pip install` from PyPI.
#
#   bash deploy/clean_install/clean_install_check.sh <source-repo> <branch> <work-dir>
#   e.g. bash deploy/clean_install/clean_install_check.sh /home/joelm/TFG/Agentic_Drone_Mission_Control integration/tfg-2026-11-25 /tmp/tfg-clean-check
set -euo pipefail
SRC=${1:?source repository}; BRANCH=${2:?branch}; WORK=${3:?new work directory}
[[ -e "$WORK" ]] && { echo "refusing: $WORK already exists" >&2; exit 2; }
mkdir -p "$WORK"
git clone --quiet --no-hardlinks --branch "$BRANCH" "$SRC" "$WORK/repo"        # local clone, no network
git -C "$WORK/repo" show-ref --verify --quiet refs/heads/main || git -C "$WORK/repo" branch --quiet main origin/main  # as a default clone
"${PYTHON:-python3.14}" -m venv "$WORK/repo/.venv"   # Python >= 3.14 (override with PYTHON=); project convention: tests and backend scripts use <repo>/.venv
"$WORK/repo/.venv/bin/python" -m pip install --quiet --upgrade pip
"$WORK/repo/.venv/bin/python" -m pip install --quiet -r "$WORK/repo/requirements-dev.txt" -c "$WORK/repo/constraints-verified.txt"
"$WORK/repo/.venv/bin/python" -m pip freeze > "$WORK/pip-freeze.txt"
cd "$WORK/repo"
# Tests that need the gitignored historical artifacts are skipped with their reason (tests/local_artifact_tests.txt).
"$WORK/repo/.venv/bin/python" -m pytest -q -p no:cacheprovider \
  tests/test_supervisor_*.py tests/test_webapp_viewer.py tests/test_multiagent_*.py tests/test_qgroundcontrol_*.py \
  tests/test_rover_*.py -rfE 2>&1 | tee "$WORK/pytest.txt" | tail -25

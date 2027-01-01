#!/usr/bin/env bash
# Coverage targets for each module (EVS-WO-001, T14). Run it after pytest with --cov.
# The general target (75%) is in pyproject; here are the targets for each file.
set -euo pipefail

gate() {
  local min="$1"; shift
  local include
  include="$(IFS=,; echo "$*")"
  echo "== ${min}%: $*"
  uv run --frozen coverage report --include="$include" --fail-under="$min" --skip-covered -m
}

# What protects the files of the user: each branch is tested.
gate 100 "*/core/paths.py" "*/core/trash.py" "*/core/verify.py" "*/core/run_context.py" \
  "*/core/imaging.py" "*/core/hashing.py" "*/core/exec.py" "*/core/presets.py" \
  "*/core/triage.py" "*/core/archives.py" "*/core/romcheck.py"
# Main command line (before, it was not measured).
gate 80 "*/emupipeline/cli.py"

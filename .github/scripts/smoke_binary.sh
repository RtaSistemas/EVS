#!/usr/bin/env bash
# Smoke test of the PyInstaller binary (EVS-WO-001, T11.5).
# Use: smoke_binary.sh <path of the binary>
# It needs the development environment (uv sync), to compare with the dev installation.
set -euo pipefail

BIN="$(realpath "$1")"
WORK="$(mktemp -d)"
trap 'kill "${WEB_PID:-0}" 2>/dev/null || true; rm -rf "$WORK"' EXIT

# Minimum isolated configuration: database in $WORK, imported by the binary itself (WO-006).
export EMUPIPELINE_SETTINGS="$WORK/settings.db"
cat > "$WORK/config.json" <<JSON
{"schema_version": 5,
 "global": {"base_dir": "$WORK/base"},
 "paths": {"dat_file": "dats/arcade.dat", "input_roms": "roms", "output_roms": "out/roms",
           "images": "media", "output_xml": "out/gamelist.xml", "output_dats": "out/dats",
           "output_reports": "output/reports", "output_logs": "out/logs"}}
JSON
mkdir -p "$WORK/base/output/reports" "$WORK/base/roms/psx"

echo "== version"
expected="emupipeline $(uv run --frozen python -c 'import emupipeline; print(emupipeline.__version__)')"
got="$("$BIN" --version)"
echo "binary: $got | package: $expected"
[ "$got" = "$expected" ]

echo "== configuration with the binary (import, set, get)"
"$BIN" config import "$WORK/config.json"
"$BIN" config set videos.crf=23
[ "$("$BIN" config get videos.crf)" = "23" ]

echo "== registered steps (binary and dev installation)"
list_ids() { awk '$1 ~ /^[a-z]+_[a-z_]+$/ {print $1}' | sort; }
"$BIN" --list-steps | list_ids > "$WORK/bin_steps.txt"
uv run --frozen emupipeline --list-steps | list_ids > "$WORK/dev_steps.txt"
cat "$WORK/bin_steps.txt"
[ -s "$WORK/bin_steps.txt" ] || { echo "ERROR: the binary has no steps"; exit 1; }
diff "$WORK/dev_steps.txt" "$WORK/bin_steps.txt"

echo "== dry-run of one step"
(cd "$WORK" && "$BIN" --step compress_roms --dry-run)

echo "== tools doctor"
"$BIN" tools doctor > /dev/null

echo "== tools check --json (the panel reads one JSON line for each event)"
"$BIN" tools check --json | python3 -c 'import json,sys; [json.loads(l) for l in sys.stdin if l.strip()]'

echo "== web panel"
PORT=8799
# Isolated HOME: the "user" destination of the tools is in $WORK.
mkdir -p "$WORK/home"
HOME="$WORK/home" "$BIN" --web --no-browser --port "$PORT" > "$WORK/web.log" 2>&1 &
WEB_PID=$!
for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:$PORT/api/info" > /dev/null 2>&1 && break
  sleep 1
done
curl -fsS "http://127.0.0.1:$PORT/api/info" > /dev/null
n_steps="$(curl -fsS "http://127.0.0.1:$PORT/api/steps" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["steps"]))')"
echo "steps in the panel: $n_steps"
[ "$n_steps" -gt 0 ]

# The panel runs subcommands with the same program ([binary, …] in PyInstaller; never
# `-m emupipeline`). Start them from the panel; the subprocess must end with success.
panel_job() {  # panel_job <POST route> <json> <GET route> <field of the last job>
  curl -fsS -X POST -H 'Content-Type: application/json' -d "$2" "http://127.0.0.1:$PORT$1" > /dev/null
  local status=""
  for _ in $(seq 1 60); do
    status="$(curl -fsS "http://127.0.0.1:$PORT$3" | python3 -c \
      "import json,sys; d=json.load(sys.stdin); j=d.get('$4') or {}; print(j.get('status',''))")"
    [ "$status" != "running" ] && [ -n "$status" ] && break
    sleep 1
  done
  echo "$1: $status"
  [ "$status" = "done" ] || { echo "ERROR: $1 ended with '$status'"; cat "$WORK/web.log"; exit 1; }
}
echo "== panel: command as a subprocess (archive pack --dry-run)"
panel_job /api/archive/pack '{"dry_run": true}' /api/commands last
echo "== panel: tools as a subprocess (tools remove … --json)"
panel_job /api/tools/run '{"action": "remove", "tools": ["chdman"], "prefix": "user"}' \
  /api/tools last_job
kill -INT "$WEB_PID"
wait "$WEB_PID" || true
echo "OK"

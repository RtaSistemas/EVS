#!/usr/bin/env bash
# Smoke test do binário PyInstaller (EVS-WO-001, T11.5).
# Uso: smoke_binary.sh <caminho do binário>
# Precisa do ambiente de desenvolvimento (uv sync) para comparar com a instalação dev.
set -euo pipefail

BIN="$(realpath "$1")"
WORK="$(mktemp -d)"
trap 'kill "${WEB_PID:-0}" 2>/dev/null || true; rm -rf "$WORK"' EXIT

# Config mínimo, isolado (base_dir dentro de $WORK).
sed "s#^  base_dir: .*#  base_dir: \"$WORK/base\"#" config.yaml.example > "$WORK/config.yaml"
mkdir -p "$WORK/base/output/reports"
export EMUPIPELINE_CONFIG="$WORK/config.yaml"

echo "== versão"
expected="emupipeline $(uv run --frozen python -c 'import emupipeline; print(emupipeline.__version__)')"
got="$("$BIN" --version)"
echo "binário: $got | pacote: $expected"
[ "$got" = "$expected" ]

echo "== steps registrados (binário x instalação dev)"
list_ids() { awk '$1 ~ /^[0-9]+$/ {print $2}' | sort; }
"$BIN" --list-steps | list_ids > "$WORK/bin_steps.txt"
uv run --frozen emupipeline --list-steps | list_ids > "$WORK/dev_steps.txt"
cat "$WORK/bin_steps.txt"
[ -s "$WORK/bin_steps.txt" ] || { echo "ERRO: o binário não tem steps"; exit 1; }
diff "$WORK/dev_steps.txt" "$WORK/bin_steps.txt"

echo "== dry-run de um step"
(cd "$WORK" && "$BIN" --step 10 --dry-run)

echo "== tools doctor"
"$BIN" tools doctor > /dev/null

echo "== painel web"
PORT=8799
"$BIN" --web --no-browser --port "$PORT" > "$WORK/web.log" 2>&1 &
WEB_PID=$!
for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:$PORT/api/info" > /dev/null 2>&1 && break
  sleep 1
done
curl -fsS "http://127.0.0.1:$PORT/api/info" > /dev/null
n_steps="$(curl -fsS "http://127.0.0.1:$PORT/api/steps" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["steps"]))')"
echo "steps no painel: $n_steps"
[ "$n_steps" -gt 0 ]
kill -INT "$WEB_PID"
wait "$WEB_PID" || true
echo "OK"

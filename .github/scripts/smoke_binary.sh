#!/usr/bin/env bash
# Smoke test do binário PyInstaller (EVS-WO-001, T11.5).
# Uso: smoke_binary.sh <caminho do binário>
# Precisa do ambiente de desenvolvimento (uv sync) para comparar com a instalação dev.
set -euo pipefail

BIN="$(realpath "$1")"
WORK="$(mktemp -d)"
trap 'kill "${WEB_PID:-0}" 2>/dev/null || true; rm -rf "$WORK"' EXIT

# Configuração mínima, isolada: banco em $WORK, importada pelo próprio binário (WO-006).
export EMUPIPELINE_SETTINGS="$WORK/settings.db"
cat > "$WORK/config.json" <<JSON
{"schema_version": 5,
 "global": {"base_dir": "$WORK/base"},
 "paths": {"dat_file": "dats/arcade.dat", "input_roms": "roms", "output_roms": "out/roms",
           "images": "media", "output_xml": "out/gamelist.xml", "output_dats": "out/dats",
           "output_reports": "output/reports", "output_logs": "out/logs"}}
JSON
mkdir -p "$WORK/base/output/reports" "$WORK/base/roms/psx"

echo "== versão"
expected="emupipeline $(uv run --frozen python -c 'import emupipeline; print(emupipeline.__version__)')"
got="$("$BIN" --version)"
echo "binário: $got | pacote: $expected"
[ "$got" = "$expected" ]

echo "== configuração pelo binário (import, set, get)"
"$BIN" config import "$WORK/config.json"
"$BIN" config set videos.crf=23
[ "$("$BIN" config get videos.crf)" = "23" ]

echo "== steps registrados (binário x instalação dev)"
list_ids() { awk '$1 ~ /^[a-z]+_[a-z_]+$/ {print $1}' | sort; }
"$BIN" --list-steps | list_ids > "$WORK/bin_steps.txt"
uv run --frozen emupipeline --list-steps | list_ids > "$WORK/dev_steps.txt"
cat "$WORK/bin_steps.txt"
[ -s "$WORK/bin_steps.txt" ] || { echo "ERRO: o binário não tem steps"; exit 1; }
diff "$WORK/dev_steps.txt" "$WORK/bin_steps.txt"

echo "== dry-run de um step"
(cd "$WORK" && "$BIN" --step compress_roms --dry-run)

echo "== tools doctor"
"$BIN" tools doctor > /dev/null

echo "== tools check --json (o painel lê uma linha JSON por evento)"
"$BIN" tools check --json | python3 -c 'import json,sys; [json.loads(l) for l in sys.stdin if l.strip()]'

echo "== painel web"
PORT=8799
# HOME isolado: o destino "user" das ferramentas fica dentro de $WORK.
mkdir -p "$WORK/home"
HOME="$WORK/home" "$BIN" --web --no-browser --port "$PORT" > "$WORK/web.log" 2>&1 &
WEB_PID=$!
for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:$PORT/api/info" > /dev/null 2>&1 && break
  sleep 1
done
curl -fsS "http://127.0.0.1:$PORT/api/info" > /dev/null
n_steps="$(curl -fsS "http://127.0.0.1:$PORT/api/steps" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["steps"]))')"
echo "steps no painel: $n_steps"
[ "$n_steps" -gt 0 ]

# O painel roda subcomandos com o mesmo programa ([binário, …] no PyInstaller; nunca
# `-m emupipeline`). Dispara pelo painel e exige que o subprocesso termine bem.
panel_job() {  # panel_job <rota POST> <json> <rota GET> <campo do último job>
  curl -fsS -X POST -H 'Content-Type: application/json' -d "$2" "http://127.0.0.1:$PORT$1" > /dev/null
  local status=""
  for _ in $(seq 1 60); do
    status="$(curl -fsS "http://127.0.0.1:$PORT$3" | python3 -c \
      "import json,sys; d=json.load(sys.stdin); j=d.get('$4') or {}; print(j.get('status',''))")"
    [ "$status" != "running" ] && [ -n "$status" ] && break
    sleep 1
  done
  echo "$1: $status"
  [ "$status" = "done" ] || { echo "ERRO: $1 terminou com '$status'"; cat "$WORK/web.log"; exit 1; }
}
echo "== painel: comando como subprocesso (archive pack --dry-run)"
panel_job /api/archive/pack '{"dry_run": true}' /api/commands last
echo "== painel: ferramentas como subprocesso (tools remove … --json)"
panel_job /api/tools/run '{"action": "remove", "tools": ["chdman"], "prefix": "user"}' \
  /api/tools last_job
kill -INT "$WEB_PID"
wait "$WEB_PID" || true
echo "OK"

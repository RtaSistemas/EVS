#!/usr/bin/env bash
# Metas de cobertura por módulo (EVS-WO-001, T14). Roda depois do pytest com --cov.
# A meta geral (75%) fica no pyproject; aqui ficam as que valem por arquivo.
set -euo pipefail

gate() {
  local min="$1"; shift
  local include
  include="$(IFS=,; echo "$*")"
  echo "== ${min}%: $*"
  uv run --frozen coverage report --include="$include" --fail-under="$min" --skip-covered -m
}

# O que protege os arquivos do usuário: todo ramo testado.
gate 100 "*/core/paths.py" "*/core/trash.py" "*/core/verify.py" "*/core/run_context.py" \
  "*/core/imaging.py" "*/core/hashing.py" "*/core/exec.py" "*/core/presets.py" \
  "*/core/triage.py" "*/core/archives.py" "*/core/romcheck.py"
# Linha de comando principal (antes fora da medição).
gate 80 "*/emupipeline/cli.py"

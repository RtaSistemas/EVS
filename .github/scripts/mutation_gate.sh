#!/usr/bin/env bash
# Teste de mutação dos módulos de segurança (EVS-WO-003 T15, D15).
# Módulos e exceções equivalentes: [tool.mutmut] no pyproject.toml.
# Falha se algum mutante sobreviver: cada sobrevivente é um teste que falta.
set -euo pipefail

children="${MUTMUT_CHILDREN:-$(nproc)}"
rm -rf mutants
uv run --frozen mutmut run --max-children "$children" > mutmut-run.log 2>&1 || {
  tail -50 mutmut-run.log
  echo "mutmut não terminou (log acima)"
  exit 2
}
uv run --frozen mutmut results --all true > mutmut-results.txt 2>/dev/null

echo "Resultado por módulo:"
awk '{split($1, a, "."); print a[3], $2}' mutmut-results.txt | sort | uniq -c

if grep -q ": suspicious" mutmut-results.txt; then
  echo "Aviso: mutantes 'suspicious' (teste instável?):"
  grep ": suspicious" mutmut-results.txt
fi

if grep -q ": survived" mutmut-results.txt; then
  echo
  echo "Mutantes sobreviventes (escreva o teste que pega cada um; veja com 'mutmut show <nome>'):"
  grep ": survived" mutmut-results.txt | while read -r name _; do
    name="${name%:}"
    echo "== $name"
    uv run --frozen mutmut show "$name" 2>/dev/null | grep -E '^[-+]' | grep -vE '^(---|[+][+][+])' || true
  done
  exit 1
fi
echo "Nenhum mutante sobreviveu."

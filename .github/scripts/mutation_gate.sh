#!/usr/bin/env bash
# Mutation test of the safety modules (EVS-WO-003 T15, D15).
# Modules and equivalent exceptions: [tool.mutmut] in pyproject.toml.
# It fails if a mutant survives: each survivor is a missing test.
set -euo pipefail

children="${MUTMUT_CHILDREN:-$(nproc)}"
rm -rf mutants
uv run --frozen mutmut run --max-children "$children" > mutmut-run.log 2>&1 || {
  tail -50 mutmut-run.log
  echo "mutmut did not end (log above)"
  exit 2
}
uv run --frozen mutmut results --all true > mutmut-results.txt 2>/dev/null

echo "Result for each module:"
awk '{split($1, a, "."); print a[3], $2}' mutmut-results.txt | sort | uniq -c

if grep -q ": suspicious" mutmut-results.txt; then
  echo "Warning: 'suspicious' mutants (unstable test?):"
  grep ": suspicious" mutmut-results.txt
fi

if grep -q ": survived" mutmut-results.txt; then
  echo
  echo "Mutants that survived (write the test that finds each one; see it with 'mutmut show <name>'):"
  grep ": survived" mutmut-results.txt | while read -r name _; do
    name="${name%:}"
    echo "== $name"
    uv run --frozen mutmut show "$name" 2>/dev/null | grep -E '^[-+]' | grep -vE '^(---|[+][+][+])' || true
  done
  exit 1
fi
echo "No mutant survived."

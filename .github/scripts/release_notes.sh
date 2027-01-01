#!/usr/bin/env bash
# Texto da página da release. Uso: release_notes.sh v5.1.0
# Falha se a tag não for a versão do pyproject.toml, ou se faltar docs/releases/<tag>.md.
set -euo pipefail
cd "$(dirname "$0")/../.."

tag="$1"
version="$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -1)"
if [ "$tag" != "v$version" ]; then
  echo "ERRO: a tag é $tag, mas o pyproject.toml diz $version" >&2
  exit 1
fi
cat "docs/releases/$tag.md"
echo
cat docs/releases/install.md

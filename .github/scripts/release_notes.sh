#!/usr/bin/env bash
# Text of the release page. Use: release_notes.sh v5.1.0
# It fails if the tag is not the version of pyproject.toml, or if docs/releases/<tag>.md is missing.
set -euo pipefail
cd "$(dirname "$0")/../.."

tag="$1"
version="$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml | head -1)"
if [ "$tag" != "v$version" ]; then
  echo "ERROR: the tag is $tag, but pyproject.toml has $version" >&2
  exit 1
fi
cat "docs/releases/$tag.md"
echo
cat docs/releases/install.md

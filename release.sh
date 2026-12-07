#!/bin/bash
# Publish a new version: everyone's app offers it the next time they start it.
# Usage: ./release.sh 1.0.1 "Short note on what changed"
set -euo pipefail
cd "$(dirname "$0")"

NEW="${1:?Usage: ./release.sh 1.0.1 \"what changed\"}"
NOTES="${2:-}"
[[ "$NEW" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Version must look like 1.0.1"; exit 1; }
[ "$(git branch --show-current)" = "main" ] || { echo "Release from the main branch."; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo "Commit your changes first."; exit 1; }

sed -i '' "s/^VERSION = \".*\"/VERSION = \"$NEW\"/" artistdb/version.py
venv/bin/python -m pytest -q
./build_mac.sh

git diff --quiet || git commit -qam "Release v$NEW"
git tag "v$NEW"
git push -q origin main "v$NEW"
gh release create "v$NEW" dist/Artist-Database.dmg dist/Artist-Database.zip \
  --title "Artist Database $NEW" --notes "$NOTES"
echo "Published v$NEW. Colleagues get it the next time they open the app."

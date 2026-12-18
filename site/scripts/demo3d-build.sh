#!/usr/bin/env bash
# Build the demo's client artwork archive from a Forever install: the nine
# characters' 3D files (demo3d.py build-roster), then every item and talent
# icon as the server's own PNGs (demo3d.py build-icons), in one
# roster-3d.tar.gz with its SHA-256.
#
#   site/scripts/demo3d-build.sh OUT [WOW_ROOT] [--release demo-3d-N]
#
# With --release, the archive, its .sha256 and the artwork notice are
# uploaded to that new GitHub release, site/demo3d-roster.sha256 pins it and
# tools/fixtures/roster_asset.py and the docs point at it; commit them after,
# with tools/fixtures/demo3d-roster-items.json (always rewritten).
# demo3d-asset.sh is the other side: it fetches and checks what this pins.
set -euo pipefail
out=${1:?usage: demo3d-build.sh OUT [WOW_ROOT] [--release demo-3d-N]}
shift
wow="/Applications/World of Warcraft"
tag=""
while (($#)); do
  case $1 in
    --release) tag=${2:?--release needs a tag like demo-3d-11}; shift 2 ;;
    *) wow=$1; shift ;;
  esac
done
repo=$(cd "$(dirname "$0")/../.." && pwd)
cd "$repo"
uv run python tools/fixtures/demo3d.py build-roster "$out" --wow-root "$wow"
# The items the new store draws: the outfits are chosen from them (generate.client_items).
cp "$out/demo3d-roster-items.json" tools/fixtures/demo3d-roster-items.json
uv run python tools/fixtures/demo3d.py build-icons "$out" --wow-root "$wow"
echo "demo3d-build.sh: $(cut -d' ' -f1 "$out/roster-3d.tar.gz.sha256"), $(du -h "$out/roster-3d.tar.gz" | cut -f1)"
[[ -z $tag ]] && exit 0
[[ $tag =~ ^demo-3d-[0-9]+$ ]] || { echo "demo3d-build.sh: a tag like demo-3d-11, not $tag" >&2; exit 2; }
previous=$(grep -o 'demo-3d-[0-9]*' tools/fixtures/roster_asset.py | head -1)
notice=$(mktemp -d)
gh release download "$previous" -p ARTWORK-NOTICE.txt -D "$notice"
gh release create "$tag" "$out/roster-3d.tar.gz" "$out/roster-3d.tar.gz.sha256" "$notice/ARTWORK-NOTICE.txt" \
  --title "Demo client artwork ($tag)" \
  --notes "The demo's 3D files and item and talent icons, read from a Forever client by site/scripts/demo3d-build.sh. Blizzard artwork: see ARTWORK-NOTICE.txt."
cp "$out/roster-3d.tar.gz.sha256" site/demo3d-roster.sha256
for f in tools/fixtures/roster_asset.py tools/manual/env.toml THIRD_PARTY.md docs/development.md; do
  sed -i.bak "s/$previous/$tag/g" "$f" && rm -f "$f.bak"
done
uv run --extra mcp python tools/manual/generate.py
echo "demo3d-build.sh: released $tag; commit the pin, demo3d-roster-items.json, roster_asset.py and the docs"

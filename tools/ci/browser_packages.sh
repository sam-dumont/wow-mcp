#!/usr/bin/env bash
# The browsers' system packages without downloading them on every run.
#
#   browser_packages.sh <cache dir> <install command...>
#
# `playwright install-deps chromium webkit` asks apt for 181 packages, 138 MB
# (ubuntu-24.04 image 20261122.23.1, 2026-12-01). On a slow day of the runner's
# Ubuntu mirror the package index still came in 20 s, and the 138 MB did not
# finish in the step's 10 minutes. Of 30 runs of the step that day, 22 took 27
# to 130 s, 6 took 376 to 595 s and 2 were cut at 10 minutes with no test run.
#
# So the downloaded packages are kept in the workflow's cache, per runner image
# and Playwright version, and put back where apt looks before the install. apt
# still reads the index and decides what to install: a package whose file is
# not here, or is not the version the index names, is downloaded as before. A
# cold or stale cache costs a download and nothing else.
#
# Only main writes the cache: pages.yml's demo job (daily, and on a push that
# reaches the demo) saves a new entry, under a key per run, when this script
# says it downloaded something (`downloaded=true` in $GITHUB_OUTPUT). ci.yml's
# pull request shards and release.yml's browser job only restore, with one
# prefix that picks the newest entry for the image and Playwright version.
# actions/cache never overwrites a key: with one fixed key the entry kept the
# image's first packages for the image's whole life, and every run fetched
# again what Ubuntu had updated since (2026-12-08, PR sam-dumont/wow-mcp#705: 24.4 of 138 MB,
# libicu-dev alone 11.9 MB, at 62 kB/s: the step's 10 minutes ran out twice
# in a row). And when each pull request shard saved its own 138 MB, those
# entries, which no other branch can read, pushed main's out of the
# repository's 10 GB: PR sam-dumont/wow-mcp#721's browser 2/3 found no entry at all and ran out
# of the 10 minutes. pr-cache-cleanup.yml deletes a pull request's caches when
# it closes.
#
# Trust: the cache is written by this repository's own runs, as the browsers'
# cache next to it is (binaries the tests run). Nothing here adds a writer.
set -euo pipefail

dir=$1
shift
archives=/var/cache/apt/archives

debs() { find "$1" -maxdepth 1 -name '*.deb' -printf '%f\n' | sort; }

mkdir -p "$dir"
# apt-get keeps what it downloads unless a setting says otherwise. The copy
# back into the cache depends on it, so it is said here and not assumed.
echo 'APT::Keep-Downloaded-Packages "true";' | sudo tee /etc/apt/apt.conf.d/99-keep-downloaded >/dev/null

# The runner image lists Microsoft's package repository, which the browsers
# don't need. When it answers 403 (2026-12-15: "InRelease 403 Forbidden ...
# is no longer signed"), apt-get update fails and with it the whole install,
# though every package comes from Ubuntu. So apt is not asked about it.
sudo find /etc/apt/sources.list.d -maxdepth 1 -name '*microsoft*' -delete

had=$(debs "$dir" | wc -l)
sudo find "$dir" -maxdepth 1 -name '*.deb' -exec cp -t "$archives" {} +
before=$(debs "$archives")

"$@"

new=$(comm -13 <(echo "$before") <(debs "$archives") | wc -l)
# A file apt can no longer download (a version the index replaced) is dropped,
# so a saved entry holds what the install uses and doesn't grow with each one.
sudo apt-get autoclean -qq
find "$dir" -maxdepth 1 -name '*.deb' -delete
find "$archives" -maxdepth 1 -name '*.deb' -exec cp -t "$dir" {} +
kept=$(debs "$dir" | wc -l)
# apt's own "Need to get x/y of archives" line above says what it downloaded.
echo "browser packages: ${had} came from the cache, ${new} downloaded, ${kept} are kept for it"
if [ "$new" -gt 0 ]; then downloaded=true; else downloaded=false; fi
echo "downloaded=${downloaded}" >> "${GITHUB_OUTPUT:-/dev/null}"

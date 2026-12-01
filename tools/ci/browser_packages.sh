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
# Trust: the cache is written by this repository's own runs, as the browsers'
# cache next to it is (binaries the tests run). Nothing here adds a writer.
set -euo pipefail

dir=$1
shift
archives=/var/cache/apt/archives

mkdir -p "$dir"
# apt-get keeps what it downloads unless a setting says otherwise. The copy
# back into the cache depends on it, so it is said here and not assumed.
echo 'APT::Keep-Downloaded-Packages "true";' | sudo tee /etc/apt/apt.conf.d/99-keep-downloaded >/dev/null

had=$(find "$dir" -maxdepth 1 -name '*.deb' | wc -l)
sudo find "$dir" -maxdepth 1 -name '*.deb' -exec cp -t "$archives" {} +

"$@"

find "$archives" -maxdepth 1 -name '*.deb' -exec cp -n -t "$dir" {} +
kept=$(find "$dir" -maxdepth 1 -name '*.deb' | wc -l)
# apt's own "Need to get x/y of archives" line above says what it downloaded.
echo "browser packages: ${had} came from the cache, ${kept} are kept for it"

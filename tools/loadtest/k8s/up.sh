#!/usr/bin/env bash
# The staging load test in a throwaway namespace (tools/loadtest/README.md).
#
#   IMAGE=ghcr.io/sam-dumont/wow-forever-coach-mcp:<tag>@sha256:<digest> tools/loadtest/k8s/up.sh
#   kubectl delete namespace wow-loadtest      # afterwards
#
# IMAGE   production wow-ui-full's image (required)
# REF     the repo ref whose tools/loadtest the pods run (default: main)
# NODE (required), ACCOUNTS, LEVELS, DURATION, WORKLOADS, REPEATS, LARGE, END_DAY, DEADLINE: launch.sh
#
# Secrets are made here, for this namespace only: nothing comes from
# production. The driver's log ends with report.md.
set -euo pipefail
: "${IMAGE:?set IMAGE to production wow-ui-full image}"
HERE=$(cd "$(dirname "$0")" && pwd)

kubectl apply -f "$HERE/namespace.yaml"
# The rest is launch.sh's, on this checkout's templates (the pods still fetch tools/loadtest at REF).
TEMPLATES=$HERE exec sh "$HERE/launch.sh"

#!/usr/bin/env bash
# The staging load test in a throwaway namespace (tools/loadtest/README.md).
#
#   IMAGE=ghcr.io/sam-dumont/wow-mcp:<tag>@sha256:<digest> tools/loadtest/k8s/up.sh
#   kubectl delete namespace wow-loadtest      # afterwards
#
# IMAGE   production wow-ui-full's image (required)
# REF     the repo ref whose tools/loadtest the pods run (default: main)
# ACCOUNTS (50), LEVELS (5,10,15,20,30), DURATION (180 s per level)
#
# Secrets are made here, for this namespace only: nothing comes from
# production. The driver's log ends with report.md.
set -euo pipefail
: "${IMAGE:?set IMAGE to production wow-ui-full image}"
REF=${REF:-main}
ACCOUNTS=${ACCOUNTS:-50}
LEVELS=${LEVELS:-5,10,15,20,30}
DURATION=${DURATION:-180}
NS=wow-loadtest
HERE=$(cd "$(dirname "$0")" && pwd)

render() {
  sed -e "s|__IMAGE__|${IMAGE}|g" -e "s|__REF__|${REF}|g" -e "s|__ACCOUNTS__|${ACCOUNTS}|g" \
      -e "s|__LEVELS__|${LEVELS}|g" -e "s|__DURATION__|${DURATION}|g" "$1"
}

kubectl apply -f "$HERE/namespace.yaml"
if ! kubectl -n "$NS" get secret wow-loadtest-auth >/dev/null 2>&1; then
  kubectl -n "$NS" create secret generic wow-loadtest-auth \
    --from-literal=proxy="$(openssl rand -hex 32)" \
    --from-literal=oidc="$(openssl rand -hex 32)" \
    --from-literal=signing="$(openssl rand -hex 32)" \
    --from-literal=zogzog="$(openssl rand 32 | base64 | tr '+/' '-_' | tr -d '=\n')"
fi
uv run python "$HERE/../seed.py" friends --accounts "$ACCOUNTS" > "${TMPDIR:-/tmp}/wow-loadtest-friends.json"
kubectl -n "$NS" create configmap wow-loadtest-friends \
  --from-file=friends.json="${TMPDIR:-/tmp}/wow-loadtest-friends.json" --dry-run=client -o yaml | kubectl apply -f -

kubectl apply -f "$HERE/victorialogs.yaml"
kubectl -n "$NS" rollout status deployment/victorialogs --timeout=5m
render "$HERE/server.yaml" | kubectl apply -f -
kubectl -n "$NS" rollout status deployment/wow-loadtest-ui --timeout=15m

kubectl -n "$NS" delete job wow-loadtest-seed wow-loadtest-drive --ignore-not-found
render "$HERE/seed-job.yaml" | kubectl apply -f -
kubectl -n "$NS" wait --for=condition=complete job/wow-loadtest-seed --timeout=2h
kubectl -n "$NS" logs job/wow-loadtest-seed --tail=3

render "$HERE/drive-job.yaml" | kubectl apply -f -
kubectl -n "$NS" wait --for=condition=complete job/wow-loadtest-drive --timeout=10h
kubectl -n "$NS" logs job/wow-loadtest-drive

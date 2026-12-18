#!/bin/sh
# The staging load test's launch, runnable from a pod in the namespace
# (tools/loadtest/README.md, "Staging"): no stdin, no uv, no openssl, no repo
# checkout. It fetches the templates from raw.githubusercontent.com at REF
# (or reads them from TEMPLATES, a folder: up.sh), renders them with sed,
# makes the test-only secrets and the friends list in the cluster, applies,
# and waits for the seeder then the driver. The driver's log ends with
# report.md.
#
# IMAGE    production wow-ui-full's image (required)
# REF      the repo ref whose tools/loadtest the pods run (default: main)
# NODE     the node (kubernetes.io/hostname) for the server: one with memory headroom (required)
# POOL     key=value, the node label every test pod is kept to (default kubernetes.io/os=linux: any node)
# REPO     owner/name of the repository the templates and tools/loadtest come from (default: this project's)
# ACCOUNTS (64), LEVELS (1,2,4,8,15 accounts active), DURATION (180 s per level)
# DEADLINE the driver's wall time cap (default: the requested load, workloads x
#          levels x repeats x DURATION, plus 3,600 s); its Job gets 600 s more
# WORKLOADS (browse,analytics,uploads), REPEATS (2), LARGE (1: the 703,150-event account)
# EXCLUDE  accounts kept out of the levels (LARGE's: a typical-only sweep)
# END_DAY  the histories' last day (default yesterday, UTC; seed and driver share it)
# TEMPLATES a local folder holding the yaml files, instead of fetching them
#
# The namespace must exist (an admin binding inside it can't create one).
set -eu
: "${IMAGE:?set IMAGE to production wow-ui-full image}"
: "${NODE:?set NODE to a node with memory headroom}"
REF=${REF:-main}
REPO=${REPO:-sam-dumont/wow-forever-coach-mcp}
POOL=${POOL:-kubernetes.io/os=linux}
POOL_KEY=${POOL%%=*}
POOL_VALUE=${POOL#*=}
ACCOUNTS=${ACCOUNTS:-64}
LEVELS=${LEVELS:-1,2,4,8,15}
DURATION=${DURATION:-180}
WORKLOADS=${WORKLOADS:-browse,analytics,uploads}
REPEATS=${REPEATS:-2}
LARGE=${LARGE:-1}
EXCLUDE=${EXCLUDE:-}
END_DAY=${END_DAY:-$(date -u -d "@$(($(date +%s) - 86400))" +%Y-%m-%d)}
count() { echo "$1" | tr ',' '\n' | grep -c .; }
LOAD=$(( $(count "$WORKLOADS") * $(count "$LEVELS") * REPEATS * DURATION ))
DEADLINE=${DEADLINE:-$((LOAD + 3600))}
JOB_DEADLINE=$((DEADLINE + 600))
NS=wow-loadtest
echo "load ${LOAD} s; driver capped at ${DEADLINE} s, its Job at ${JOB_DEADLINE} s; the seed comes first (up to 3 h)"
BASE=https://raw.githubusercontent.com/$REPO/$REF/tools/loadtest/k8s

fetch() {
  if [ -n "${TEMPLATES:-}" ]; then
    cat "$TEMPLATES/$1"
  elif command -v curl >/dev/null 2>&1; then
    curl -fsSL "$BASE/$1"
  else
    wget -qO- "$BASE/$1"
  fi
}

render() {
  fetch "$1" | sed -e "s|__IMAGE__|${IMAGE}|g" -e "s|__REF__|${REF}|g" -e "s|__ACCOUNTS__|${ACCOUNTS}|g" \
    -e "s|__LEVELS__|${LEVELS}|g" -e "s|__DURATION__|${DURATION}|g" \
    -e "s|__NODE__|${NODE}|g" -e "s|__POOL_KEY__|${POOL_KEY}|g" -e "s|__POOL_VALUE__|${POOL_VALUE}|g" -e "s|__REPO__|${REPO}|g" -e "s|__WORKLOADS__|${WORKLOADS}|g" -e "s|__REPEATS__|${REPEATS}|g" \
    -e "s|__LARGE__|${LARGE}|g" -e "s|__EXCLUDE__|${EXCLUDE}|g" -e "s|__END_DAY__|${END_DAY}|g" \
    -e "s|__JOB_DEADLINE__|${JOB_DEADLINE}|g" -e "s|__DEADLINE__|${DEADLINE}|g"
}

hex32() { head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; }

if ! kubectl -n "$NS" get secret wow-loadtest-auth >/dev/null 2>&1; then
  kubectl -n "$NS" create secret generic wow-loadtest-auth \
    --from-literal=proxy="$(hex32)" --from-literal=oidc="$(hex32)" --from-literal=signing="$(hex32)" \
    --from-literal=zogzog="$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n')"
fi

# WOW_FRIENDS_FILE for accounts 1..ACCOUNTS, as `seed.py friends` writes it (accounts.friends).
friends=$(mktemp)
{
  printf '{'
  i=1
  while [ "$i" -le "$ACCOUNTS" ]; do
    [ "$i" -gt 1 ] && printf ','
    printf '\n "loadtest-%04d": "lt%04d"' "$i" "$i"
    i=$((i + 1))
  done
  printf '\n}\n'
} > "$friends"
kubectl -n "$NS" create configmap wow-loadtest-friends --from-file=friends.json="$friends" \
  --dry-run=client -o yaml | kubectl apply -f -
rm -f "$friends"

render victorialogs.yaml | kubectl apply -f -
kubectl -n "$NS" rollout status deployment/victorialogs --timeout=5m
render server.yaml | kubectl apply -f -
kubectl -n "$NS" rollout status deployment/wow-loadtest-ui --timeout=15m

kubectl -n "$NS" delete job wow-loadtest-seed wow-loadtest-drive --ignore-not-found
render seed-job.yaml | kubectl apply -f -
kubectl -n "$NS" wait --for=condition=complete job/wow-loadtest-seed --timeout=3h
kubectl -n "$NS" logs job/wow-loadtest-seed --tail=3

render drive-job.yaml | kubectl apply -f -
kubectl -n "$NS" wait --for=condition=complete job/wow-loadtest-drive --timeout=$((JOB_DEADLINE + 60))s || true
kubectl -n "$NS" logs job/wow-loadtest-drive

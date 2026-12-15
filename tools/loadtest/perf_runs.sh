#!/usr/bin/env bash
# The runs of .github/workflows/perf.yml, from the job's workspace (head/ and,
# for a comparison, base/ checked out there). BENCH: a tools/loadtest module
# and its arguments; RUNS per ref; MEMORY and CPUS: the server's cgroup.
# Each run gets a fresh cgroup v2 folder (its memory.peak is that run's):
# save_trace moves only its server into it and keeps its clients on the
# other CPUs; any other module runs whole inside it. Base and head alternate.
# Writes perf-out/<ref>-<n>/{stdout.log,run.json}.
set -euo pipefail
OUT=$PWD/perf-out
mkdir -p "$OUT"
read -r -a ARGS <<< "$BENCH"
MODULE=${ARGS[0]}
ARGS=("${ARGS[@]:1}")
CG=/sys/fs/cgroup
echo "+cpuset +cpu +memory" | sudo tee "$CG/cgroup.subtree_control" > /dev/null
sudo swapoff -a
LAST=$(( $(nproc) - 1 ))
SERVER_LAST=${CPUS##*-}
CLIENT_CPUS="$(( SERVER_LAST + 1 ))-$LAST"
[ "$SERVER_LAST" -lt "$LAST" ] || CLIENT_CPUS="0-$LAST"
export SQLITE_TMPDIR=$RUNNER_TEMP  # disk, like the image's /data
# The runner's processor, in every run.json: two runs on different hosts differ
# by a third in CPU-seconds for the same commit, so compare runs of one job only.
MODEL=$(lscpu | sed -n 's/^Model name: *//p' | head -n 1 | tr -d '"\\')
failed=0
refs=(head)
[ -d base ] && refs=(base head)
for i in $(seq 1 "$RUNS"); do
  for ref in "${refs[@]}"; do
    label=$ref-$i
    group=$CG/wow-perf-$label
    sudo mkdir "$group"
    echo "$CPUS" | sudo tee "$group/cpuset.cpus" > /dev/null
    echo "$MEMORY" | sudo tee "$group/memory.max" > /dev/null
    echo 0 | sudo tee "$group/memory.swap.max" > /dev/null
    dir=$OUT/$label
    mkdir -p "$dir"
    status=0
    start=$(date +%s.%N)
    if [ "$MODULE" = save_trace ]; then
      (cd "$ref" && taskset -c "$CLIENT_CPUS" uv run --frozen python tools/loadtest/save_trace.py run \
        --out "$dir/run" --server-cgroup "$group" --seed "$i" "${ARGS[@]}") > "$dir/stdout.log" 2>&1 || status=$?
    else
      extra=()
      [ "$MODULE" = run_local ] && extra=(--out "$dir/run")
      (cd "$ref" && bash -c 'echo $$ | sudo tee "$0/cgroup.procs" > /dev/null; exec "$@"' "$group" \
        uv run --frozen python -m "tools.loadtest.$MODULE" "${ARGS[@]}" "${extra[@]}") > "$dir/stdout.log" 2>&1 || status=$?
    fi
    end=$(date +%s.%N)
    usage=$(sed -n 's/^usage_usec //p' "$group/cpu.stat")
    oom=$(sed -n 's/^oom_kill //p' "$group/memory.events")
    peak=$(cat "$group/memory.peak")
    sha=$(git -C "$ref" rev-parse HEAD)
    printf '{"label":"%s","ref":"%s","commit":"%s","status":%s,"wall_s":%s,"cgroup_cpu_s":%s,"cgroup_peak":%s,"oom_kill":%s,"memory_max":"%s","cpus":"%s","client_cpus":"%s","cpu_model":"%s"}\n' \
      "$label" "$ref" "$sha" "$status" "$(echo "$end - $start" | bc)" "$(echo "scale=3; $usage / 1000000" | bc)" \
      "$peak" "${oom:-0}" "$MEMORY" "$CPUS" "$CLIENT_CPUS" "$MODEL" > "$dir/run.json"
    cat "$dir/run.json"
    tail -n 5 "$dir/stdout.log"
    sudo rmdir "$group" || true
    [ "$status" -eq 0 ] || failed=1
  done
done
exit "$failed"  # every run is kept and summarized; a failed one fails the job

#!/usr/bin/env bash
# Proves .gitleaks.toml's allowlists still let a real key through: fake keys
# must be flagged, the KB's own vec/unvec op lines must not. The fakes are
# fixed (a random one sometimes falls under the rule's entropy floor) and
# joined at run time, so this file holds no whole key for the scan to find.
# Run by CI's audit job before the real scan.
set -euo pipefail
config="$(cd "$(dirname "$0")/.." && pwd)/.gitleaks.toml"
dir="$(mktemp -d)"
trap 'rm -rf "$dir"' EXIT
hex() { od -An -N20 -tx1 /dev/urandom | tr -d ' \n'; }
fake32="Xk7pQ2mZ9vR4""tL8wB3nH6yJ1cF5gD0s"
fake40="aN4qW8eR2tY6""uI0oP3sD7fG1hJ5kL9zX2cV6bM8"
b64="$(head -c 96 /dev/urandom | base64 | tr -d '\n')"
mkdir -p "$dir/flag" "$dir/pass"
# Must be flagged: a generic key, and a non-hex value in the KB op shape.
printf 'api_key = "%s"\n' "$fake32" >"$dir/flag/settings.py"
printf '{"op":"unvec","key":"%s"}\n' "$fake40" >"$dir/flag/ops.jsonl"
# Must pass: the KB's own ops, a SHA-1 key and a base64 embedding.
printf '{"op":"unvec","key":"%s"}\n{"op":"vec","key":"%s","v":"%s"}\n' \
  "$(hex)" "$(hex)" "$b64" >"$dir/pass/ops.jsonl"
report="$dir/report.json"
gitleaks dir --no-banner --redact --exit-code 0 --config "$config" \
  --report-format json --report-path "$report" "$dir" >/dev/null 2>&1
fail=0
for f in flag/settings.py flag/ops.jsonl; do
  if ! grep -q "\"$dir/$f\"" "$report"; then echo "canary not flagged: $f"; fail=1; fi
done
if grep -q "\"$dir/pass/" "$report"; then echo "KB op line flagged"; fail=1; fi
[ "$fail" = 0 ] && echo "gitleaks canary: fakes flagged, KB ops allowed"
exit "$fail"

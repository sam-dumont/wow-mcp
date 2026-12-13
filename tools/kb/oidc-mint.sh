#!/usr/bin/env bash
# Writes a fresh GitHub ID token for Anthropic's workload identity
# federation to $RUNNER_TEMP/anthropic-oidc. GitHub's ID tokens live about
# five minutes and the SDK re-reads the file at every exchange (the access
# token it gets back lives ten): a token minted at the top of the job was
# refused (401) by the community step 6 minutes later (2026-11-23). Run the
# model through tools/kb/with-oidc.sh, which mints before the command and
# again every few minutes while it runs; never call this by itself.
# The file is replaced atomically, so a read never sees half a token.
set -eu
set -o pipefail
# The ID-token endpoint answers 504 now and then (2026-11-23): without pipefail
# the failed curl fed jq nothing, an empty token file was written and the
# community step died with "Identity token file is empty". Retry, and fail here
# if no token came back.
# One token per audience: Anthropic's always, OpenAI's when its federation is
# set (OPENAI_WIF_PROVIDER_ID; the fallback in tools/kb/provider.py).
mint() {
  local audience=$1 out=$2 token="" attempt
  for attempt in 1 2 3 4 5; do
    token=$(curl -sSf -H "Authorization: bearer $ACTIONS_ID_TOKEN_REQUEST_TOKEN" \
      "$ACTIONS_ID_TOKEN_REQUEST_URL&audience=$audience" | jq -r '.value // empty') || token=""
    [ -n "$token" ] && break
    echo "oidc-mint: attempt $attempt got no token for $audience" >&2
    sleep $((attempt * 5))
  done
  [ -n "$token" ] || { echo "oidc-mint: no ID token for $audience after 5 attempts" >&2; return 1; }
  echo "::add-mask::$token"
  umask 077
  printf '%s' "$token" > "$out.new"
  mv "$out.new" "$out"
}
mint https://api.anthropic.com "$RUNNER_TEMP/anthropic-oidc"
if [ -n "${OPENAI_WIF_PROVIDER_ID:-}" ]; then
  mint https://api.openai.com/v1 "${OPENAI_IDENTITY_TOKEN_FILE:-$RUNNER_TEMP/openai-oidc}"
fi

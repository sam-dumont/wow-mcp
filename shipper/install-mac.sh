#!/bin/bash
# Installs wow-forever-coach for the current macOS user: a launchd agent that runs
# when WoW saves its SavedVariables and every 5 minutes, and Polestar
# Recorder in the AddOns folder (wow_stats.py --install-recorder). No admin
# needed.
# Safe to rerun: after updating wow_stats.py, after a new character's first
# logout (its SavedVariables folder joins the watch list), after editing
# wow_dir in the config.
# WOW_FOREVER_COACH_NO_LOAD=1 writes everything but leaves launchd alone (to try the
# installer under a throwaway HOME without touching the real agent).
# WOW_FOREVER_COACH_QUIET=1 (the one-line installers) prints only the closing
# checklist (wow_stats.py --preflight): what works, and the one fix for each
# thing that doesn't.
set -euo pipefail

LABEL=local.wow-forever-coach
HERE=$(cd "$(dirname "$0")" && pwd)
DEST_DIR="$HOME/.local/share/wow-forever-coach"
SCRIPT="$DEST_DIR/wow_stats.py"
# 1.0.0 renamed wow-stats: 0.16's WOW_STATS_* names are read for one more
# version, and a 0.16 install (folder, config, log, agent) moves below.
QUIET="${WOW_FOREVER_COACH_QUIET:-${WOW_STATS_QUIET:-0}}"
NO_LOAD="${WOW_FOREVER_COACH_NO_LOAD:-${WOW_STATS_NO_LOAD:-0}}"
CONF="${WOW_FOREVER_COACH_CONFIG:-${WOW_STATS_CONFIG:-$HOME/.config/wow-forever-coach/config.toml}}"
# A 0.16 shipper that updated itself names its own config, which moves.
[ "$CONF" = "$HOME/.config/wow-stats/config.toml" ] && CONF="$HOME/.config/wow-forever-coach/config.toml"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
OLD_LABEL=local.wow-stats
OLD_DIR="$HOME/.local/share/wow-stats"
OLD_PLIST="$HOME/Library/LaunchAgents/$OLD_LABEL.plist"

say() { [ "$QUIET" = 1 ] || printf '%s\n' "$*"; }

xml_escape() {
  local s=$1
  s=${s//&/&amp;}
  s=${s//</&lt;}
  s=${s//>/&gt;}
  printf '%s' "$s"
}

# Python 3.11+: through uv when it is installed, else python3.
prog=()
for c in "$HOME/.local/bin/uv" /opt/homebrew/bin/uv "$(command -v uv || true)"; do
  if [ -n "$c" ] && [ -x "$c" ]; then prog=("$c" run --quiet --script); break; fi
done
if [ ${#prog[@]} -eq 0 ]; then
  for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 "$(command -v python3 || true)"; do
    if [ -n "$c" ] && [ -x "$c" ] && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      prog=("$c"); break
    fi
  done
fi
[ ${#prog[@]} -gt 0 ] || { echo "needs uv (https://docs.astral.sh/uv/) or Python 3.11+" >&2; exit 1; }

# From wow-stats (0.16): a 0.16 shipper runs this from its own folder, which
# moves: the files are read from a copy.
case "$HERE/" in "$OLD_DIR"/*)
  copy=$(mktemp -d); trap 'rm -rf "$copy"' EXIT
  cp -p "$HERE"/* "$copy"/; HERE=$copy ;;
esac
# The config and the logs move first; the old agent and its folder go only
# once the new agent runs (below), so a stop halfway leaves one that works,
# and the next update check runs this again. The old config place stays a
# link to the new one meanwhile, so the old agent still reads it.
moved=$("${prog[@]}" "$HERE/wow_stats.py" --migrate)
[ -z "$moved" ] || say "$moved"

# A copy, so moving or updating the download doesn't break the agent.
mkdir -p "$DEST_DIR" "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
install -m 755 "$HERE/wow_stats.py" "$SCRIPT"
# Sending to foreverdb.net (config: foreverdb_send = true) lives in a file of its own, beside the script.
if [ -f "$HERE/foreverdb_send.py" ]; then install -m 644 "$HERE/foreverdb_send.py" "$DEST_DIR/foreverdb_send.py"; fi
# The GPL's text (the one-line installer carries it): the program's license, next to it.
if [ -f "$HERE/LICENSE" ]; then install -m 644 "$HERE/LICENSE" "$DEST_DIR/LICENSE"; fi
say "script: $SCRIPT (runs with: ${prog[*]})"

if [ ! -f "$CONF" ]; then
  mkdir -p "$(dirname "$CONF")"
  (umask 077; cp "$HERE/config.example.toml" "$CONF")
  say "config: $CONF created from the example; fill in [ship] to send events"
fi
chmod 600 "$CONF"

WOW=$("${prog[@]}" "$SCRIPT" --print-wow-dir)
# Polestar Recorder (not on CurseForge): the pinned release, checked. A
# failed download doesn't stop the install; it says why on stderr.
if [ "$QUIET" = 1 ]; then
  "${prog[@]}" "$SCRIPT" --install-recorder 2>/dev/null || true  # the checklist says if it's missing
else
  "${prog[@]}" "$SCRIPT" --install-recorder || true
fi
watch=""
shopt -s nullglob
for d in "$WOW"/WTF/Account/*/SavedVariables "$WOW"/WTF/Account/*/*/*/SavedVariables; do
  [ -d "$d" ] || continue
  watch+="    <string>$(xml_escape "$d")</string>"$'\n'
done
shopt -u nullglob
if [ -z "$watch" ]; then
  echo "no SavedVariables folder under $WOW/WTF/Account: log in once in WoW, or set wow_dir in $CONF" >&2
  exit 1
fi

program=""
for a in "${prog[@]}" "$SCRIPT"; do
  program+="    <string>$(xml_escape "$a")</string>"$'\n'
done

tmp=$(mktemp)
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    @WATCH_PATHS@) printf '%s' "$watch"; continue ;;
    @PROGRAM@) printf '%s' "$program"; continue ;;
  esac
  line=${line//@HOME@/"$(xml_escape "$HOME")"}
  printf '%s\n' "$line"
done < "$HERE/wow-stats.plist" > "$tmp"
plutil -lint -s "$tmp"
mv "$tmp" "$PLIST"
chmod 644 "$PLIST"
say "agent: $PLIST ($(printf '%s' "$watch" | grep -c '<string>') watched folders in $WOW)"

if [ "$NO_LOAD" = 1 ]; then
  say "agent: not loaded (WOW_FOREVER_COACH_NO_LOAD=1)"
else
  # Reload: bootout is asynchronous, so bootstrap may need a few tries.
  domain="gui/$(id -u)"
  launchctl bootout "$domain/$LABEL" 2>/dev/null || true
  for _ in 1 2 3 4 5; do
    if launchctl bootstrap "$domain" "$PLIST" 2>/dev/null; then break; fi
    sleep 1
  done
  launchctl print "$domain/$LABEL" >/dev/null
  launchctl kickstart "$domain/$LABEL"
  say "agent: loaded and started; log in ~/Library/Logs/wow-forever-coach.log"
fi
# From wow-stats (0.16): the old agent stops now that the new one runs (the
# archive's lock keeps two runs from overlapping meanwhile), then its folder
# goes, the previous version beside the new script.
if [ -f "$OLD_PLIST" ]; then
  [ "$NO_LOAD" = 1 ] || launchctl bootout "gui/$(id -u)/$OLD_LABEL" 2>/dev/null || true
  rm -f "$OLD_PLIST"
  say "agent: the old one ($OLD_LABEL) is stopped and removed"
fi
# The link the config's move left for the old agent (migrate.py): it is gone.
if [ -L "$HOME/.config/wow-stats" ] && [ ! -f "$OLD_PLIST" ]; then
  rm -f "$HOME/.config/wow-stats"
fi
if [ -d "$OLD_DIR" ]; then
  if [ -f "$OLD_DIR/wow_stats.py.prev" ] && [ ! -f "$DEST_DIR/wow_stats.py.prev" ]; then
    mv "$OLD_DIR/wow_stats.py.prev" "$DEST_DIR/wow_stats.py.prev"
  fi
  rm -rf "$OLD_DIR"
  say "script: the old folder ($OLD_DIR) is removed"
fi
# The agent's own files, next to the script once it is set up: the
# shipper's auto-update compares them with its server's and runs this
# installer again when they changed.
if [ "$HERE" != "$DEST_DIR" ]; then
  install -m 644 "$HERE/install-mac.sh" "$DEST_DIR/install-mac.sh"
  install -m 644 "$HERE/wow-stats.plist" "$DEST_DIR/wow-stats.plist"
fi

# The checklist: exits non-zero only when the install can't work as it is.
say ""
"${prog[@]}" "$SCRIPT" --preflight

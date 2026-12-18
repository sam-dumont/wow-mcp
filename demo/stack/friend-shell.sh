# Sourced before VHS starts, again inside its terminal (login shells can
# reorder PATH), and before the non-interactive demo/lab installer.
shim=${DEMO_FRIEND_SHELL%/*}/shims
export PATH="$shim:$PATH"
[[ -x "$shim/launchctl" && $(command -v launchctl) == "$shim/launchctl" &&
   $WOW_FOREVER_COACH_CONFIG == "$HOME/.config/wow-forever-coach/config.toml" &&
   -d "$WOW_FOREVER_COACH_WOW_DIR/WTF" ]] || { echo "invalid demo installer environment" >&2; exit 1; }
cd "$HOME" || exit 1

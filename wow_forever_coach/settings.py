"""What the server was started with, read from the environment once: the
page (wow_forever_coach.ui, wow_forever_coach.views), the MCP and the analysis read the same
WEIGHTS, PRICE_DAYS and state folders through settings_from_env."""

from __future__ import annotations

from dataclasses import dataclass, field

from wow_forever_coach import ahshared, gearmode


@dataclass
class Settings:
    """What the UI server was started with (wow_forever_coach.ui reads the environment)."""

    view: str = "full"  # "full" or "public"
    default_char: str = ""
    price_days: int = 90
    weights: dict = field(default_factory=dict)  # WEIGHTS: character -> spec the gear is scored for
    ah_shared: str = ""  # AH_SHARED_STORE: the install's shared auction scans (wow_forever_coach.ahshared)
    # Where the person's per-character choices are kept (ANALYSIS_STATE_DIR,
    # WOW_STATE_DIR: wow_forever_coach.gearmode), for the PvP rewards toggle every
    # gear answer reads (gear_inputs).
    state: dict = field(default_factory=dict)
    extra: dict = field(default_factory=dict)


class ConfigError(SystemExit):
    """A setting the server can't start with (wow_forever_coach.ui stops on it)."""


def parse_weights(raw: str) -> dict[str, str]:
    """WEIGHTS=Testpriest-Fixture:shadow,Other-Name:holy -> {character: spec}:
    the spec each character's gear is scored for, over what its add-ons say
    (owner, 2026-11-18: the weights are the player's choice, the talents are
    shown as they are)."""
    out = {}
    for pair in (p.strip() for p in raw.split(",")):
        if not pair:
            continue
        char, sep, spec = pair.partition(":")
        if not sep or not char.strip() or not spec.strip():
            raise ConfigError(f"WEIGHTS: {pair!r} is not Character-Name:spec")
        out[char.strip().replace(" ", "-")] = spec.strip().lower()
    return out


def settings_from_env(env: dict, view: str = "full") -> Settings:
    """The one place Settings are read from the environment: the page
    (wow_forever_coach.ui) and the MCP (wow_forever_coach.mcp.tools._views) both call it, so
    both score the gear for the same WEIGHTS. Review-3: the MCP built a bare
    Settings, its `weights` stayed empty, and its gear_options scored the
    add-on's spec while the page scored the configured one."""
    return Settings(view=view, default_char=env.get("DEFAULT_CHAR", ""),
                    price_days=int(env.get("PRICE_DAYS", str(ahshared.PRICE_DAYS))),
                    weights=parse_weights(env.get("WEIGHTS", "")),
                    ah_shared=ahshared.location(env),
                    state={k: env[k] for k in ("ANALYSIS_STATE_DIR", "WOW_STATE_DIR", gearmode.PUBLISHED)
                           if env.get(k)})

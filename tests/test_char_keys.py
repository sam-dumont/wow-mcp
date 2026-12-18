"""One character, one key, in every feed (audit 2026-11-28, F1).

A shipper before this change filed the combat log's rows (wow-combatlog,
wow-player) under the character's first name alone: Forever's log writes
"First-Surname-Realm-Region" and the shipper cut it at the first hyphen
(shipper cl_player now resolves it). Those rows are stored; the store is
append-only, so they are read as the one character they can only be. The
shipper's side is tests/test_shipper_fights.py
(test_every_combat_log_event_carries_the_folder_key)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from tests import degraded as D
from wow_forever_coach import names, ui
from wow_forever_coach.mcp import tools as T
from wow_forever_coach.mcp.store import Store as MStore
from wow_forever_coach.plan import facts
from wow_forever_coach.stores import parse_t

pytestmark = pytest.mark.usefixtures("demo_clock")

FIRST = D.CHAR.split("-")[0]


def test_a_first_name_alone_is_the_one_character_it_starts():
    assert names.first_name_aliases(["Testchar-Demo", "Testchar", "Other-Fixture"]) == {"Testchar": "Testchar-Demo"}
    # Two characters with that first name: it can't be told, left as it is.
    assert names.first_name_aliases(["Testchar-Demo", "Testchar-Beta", "Testchar"]) == {}
    assert names.first_name_aliases(["Testchar Demo", "Testchar"]) == {"Testchar": "Testchar-Demo"}
    assert names.first_name_aliases(["Testchar-Demo"]) == {}


@pytest.fixture(scope="module")
def short_key_store(tmp_path_factory):
    """The demo, and the combat log's rows under the first name alone after
    the demo's last event (an old shipper's, as the real store has them)."""
    rows = D.rows_for("full", short=True)
    last = max(parse_t(r["_time"]) for r in rows if r.get("char") == D.CHAR)
    late = (last + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    rows += [{"_time": late, "feed": "wow-combatlog", "char": FIRST, "source_id": "cl:fixture:1",
              "event": "SPELL_DAMAGE", "_msg": "SPELL_DAMAGE"},
             {"_time": late, "feed": "wow-player", "char": FIRST, "source_id": "player:combatlog:fixture",
              "player": "Nearby-Gamma", "context": "combat", "source": "combatlog", "_msg": "combat Nearby-Gamma"}]
    tmp = tmp_path_factory.mktemp("keys")
    stores, vl = D.store_env("sqlite", rows, tmp)
    env = {"VIEW": "full", "AUTH": "none", "BIND": "127.0.0.1", **stores, "MODEL3D": "off", "HOME": str(tmp),
           "ANALYSIS_STATE_DIR": str(tmp), "WOW_ITEMS": "off"}
    yield env
    vl.close()


def test_every_feed_of_a_character_reads_as_one_key(short_key_store):
    env = short_key_store
    chars = [c["char"] for c in ui.App(env).views.chars()]
    assert FIRST not in chars and D.CHAR in chars
    # No key is another key's first part.
    assert not [c for c in chars for o in chars if o != c and o.startswith(c + "-")]
    # The newest events are the old shipper's: the newest character is still the real one.
    ctx = T.Ctx(store=MStore.from_env(env), env=env)
    assert T.resolve_char(ctx, {}) == D.CHAR
    assert facts.last_seen(facts.store_for(env, None)) == D.CHAR
    summary = T.call(ctx, "character_summary", {"char": D.CHAR})
    assert FIRST not in summary["other_characters"]

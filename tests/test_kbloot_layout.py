"""kbloot reads its lane from the KB (wow_forever_coach.kb.api), and says so when the KB lacks it: the image once had no
lane and gave no drops, silently."""

import logging

from tests import kbtest
from wow_forever_coach.plan import kbloot

LANE = {"statements": [{"title": "The Drowned City (dungeon)", "text": "Drops: • Boss One: Briny Sash"}]}


def test_lane_is_read_from_the_kb(tmp_path):
    with kbtest.use(tmp_path, {"research/dungeons.json": LANE}):
        assert kbloot._statements() == tuple(LANE["statements"])
    kbloot._statements.cache_clear()


def test_a_missing_lane_warns(tmp_path, caplog):
    with kbtest.use(tmp_path, {"rules.json": {"rules": {}}}):
        with caplog.at_level(logging.WARNING, logger=kbloot.log.name):
            assert kbloot._statements() == ()
        assert "dungeon drops will be empty" in caplog.text
    kbloot._statements.cache_clear()

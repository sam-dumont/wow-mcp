"""A backfill rebuilds each archived version from ARCHIVED_SOURCES' files
only: a saved file the shipper reads live and the pattern leaves out can't
be rebuilt (overlap audit: three Altoholic modules were missing)."""

import re
from pathlib import Path

SHIPPER = Path(__file__).resolve().parents[1] / "shipper" / "wow_stats.py"


def test_every_saved_file_read_live_is_archived(shipper):
    read = set(re.findall(r'"([A-Za-z_]+)\.lua"', SHIPPER.read_text()))
    assert {"DataStore_Spells", "DataStore_Stats", "DataStore_Agenda"} <= read
    missing = [f for f in sorted(read)
               if not (shipper.ARCHIVED_SOURCES.match(f"Account/A/SavedVariables/{f}.lua")
                       or shipper.ARCHIVED_SOURCES.match(f"Account/A/Realm/Char/SavedVariables/{f}.lua"))]
    assert missing == []

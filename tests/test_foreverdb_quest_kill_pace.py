"""Quest-kill pace from ForeverDB's planner calibration (owner, 2026-11-28):
the seconds a "kill N" quest objective takes per five-level band, for
planning quest time. Shipped as "kill speed" in 0.13.5 and renamed: a sample
holds the search for the next mob, respawns and drinking, so it is no measure
of kill speed (the combat log's fights are: tests/test_fight_metrics.py).

Meaning, from the addon's PlannerCalib.lua (0.77): ForeverDB_DB.planCalib[<guid>]
.bands["<floor(level / 5)>"].kill is the last 9 samples (oldest first) of
"seconds per kill on a kill-N objective" in that band; a band only gets samples
while the character is in it, so it is frozen once he leaves it.

Everything here is made up: invented names, a made-up GUID, no real realm.
"""

import contextlib
import io
import json
import os

from wowstats import ingest
from wowstats.analysis import prep

GUID = "Player-0000-00000001"
CHAR = "Testpriest-Fixture"


def lua(bands: dict, level: int | None = 41, pace_lv: int | None = 42, **top) -> str:
    def lst(v):
        return "{" + ",".join(f"[{i}] = {x}" for i, x in enumerate(v, 1)) + "}"

    b = ""
    for band, d in bands.items():
        b += f'["{band}"] = {{' + ",".join(f'["{k}"] = {lst(v)}' for k, v in d.items()) + "},\n"
    pace = f'["pace"] = {{["lv"] = {pace_lv}, ["c"] = {{[1] = 99.9}}}},' if pace_lv else ""
    return (f'ForeverDB_DB = {{\n["planCalib"] = {{["{GUID}"] = {{["v"] = 1, ["kill"] = {lst([1.5])}, '
            f'["hearth"] = {{["name"] = "Secret Inn", ["m"] = 1, ["x"] = 1, ["y"] = 2}}, ["bands"] = {{\n{b}}}}}}},\n'
            f'["armory"] = {{["{GUID}"] = {{["name"] = "Testpriest", ["surname"] = "Fixture", '
            f'["level"] = {level}, ["time"] = 1795857631}}}},\n'
            f'["obsChar"] = {{["{GUID}"] = {{{pace}}}}},\n}}\n')


BANDS = {"7": {"kill": [30.5, 40, 50.25], "item": [3, 4], "object": [60], "run": [7, 7]},
         "8": {"kill": [20, 25, 30, 35, 40, 45, 50, 55, 60], "item": [3], "object": [10, 11]}}


def account(tmp_path, text, mtime=1795857700):
    acct = tmp_path / "WTF" / "Account" / "ACCT"
    (acct / "SavedVariables").mkdir(parents=True, exist_ok=True)
    f = acct / "SavedVariables" / "ForeverDB.lua"
    f.write_text(text, encoding="utf-8")
    os.utime(f, (mtime, mtime))
    return acct


def run(shipper, acct, state, chars=None) -> list[dict]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        shipper.extract_quest_kill_pace(acct, {CHAR: {}} if chars is None else chars, state, shipper.Out(dry=True))
    return [json.loads(x) for x in buf.getvalue().splitlines()]


def test_one_event_per_character_with_the_bands(shipper, tmp_path):
    [ev] = run(shipper, account(tmp_path, lua(BANDS)), {})
    assert ev["feed"] == "wow-foreverdb" and ev["kind"] == "quest_kill_pace" and ev["char"] == CHAR
    assert ev["_time"] == shipper.iso(1795857700)  # the file's own time, not the run's
    assert ev["level"] == 42  # the level of the latest pace sample, else the armory's
    # [band, kill, item, object] with the samples oldest first; run (yards a second) is no kill.
    assert ev["ks_bands"] == [["7", [30.5, 40, 50.25], [3, 4], [60]],
                              ["8", [20, 25, 30, 35, 40, 45, 50, 55, 60], [3], [10, 11]]]
    assert set(ev) <= shipper.EVENT_BASE | shipper.FDB_KEYS
    assert len(json.dumps(ev)) < 1500
    text = json.dumps(ev)
    for never in ("Secret Inn", GUID, "99.9", "hearth"):
        assert never not in text
    assert ingest.screen(ev)["kind"] == "quest_kill_pace" and ev["source_id"].startswith("quest_kill_pace:")


def test_level_falls_back_to_the_armory(shipper, tmp_path):
    [ev] = run(shipper, account(tmp_path, lua(BANDS, level=41, pace_lv=None)), {})
    assert ev["level"] == 41


def test_sent_again_only_when_the_samples_change(shipper, tmp_path):
    state: dict = {}
    acct = account(tmp_path, lua(BANDS))
    [first] = run(shipper, acct, state)
    assert run(shipper, acct, state) == []
    bands = {**BANDS, "8": {**BANDS["8"], "kill": [25, 30, 35, 40, 45, 50, 55, 60, 70]}}
    [second] = run(shipper, account(tmp_path, lua(bands), 1795860000), state)
    assert second["source_id"] != first["source_id"]
    assert second["ks_bands"][1][1][-1] == 70
    # a level-up alone is news too: the same samples at another level
    [third] = run(shipper, account(tmp_path, lua(bands, pace_lv=43), 1795861000), state)
    assert third["level"] == 43


def test_only_the_roster_and_only_what_is_there(shipper, tmp_path):
    acct = account(tmp_path, lua(BANDS))
    assert run(shipper, acct, {}, chars={"Other-Fixture": {}}) == []
    assert run(shipper, account(tmp_path, lua({})), {}) == []  # no samples
    assert run(shipper, account(tmp_path, lua({"8": {"run": [7]}})), {}) == []  # a run speed is no kill
    junk = lua({"8": {"kill": [1, 2]}}).replace("[1] = 1,", '[1] = "x",')
    [ev] = run(shipper, account(tmp_path, junk), {})
    assert ev["ks_bands"] == [["8", [2], [], []]]
    nope = tmp_path / "x" / "Account" / "ACCT"
    (nope / "SavedVariables").mkdir(parents=True)
    assert run(shipper, nope, {}) == []


def test_the_archive_replays_each_version(shipper, tmp_path):
    """backfill() runs the extractors once per archived version with one state:
    every version whose samples differ is one event, at that version's time."""
    state: dict = {}
    early = run(shipper, account(tmp_path, lua(BANDS), 1795000000), state)
    later = run(shipper, account(tmp_path, lua({**BANDS, "7": {"kill": [31]}}), 1795100000), state)
    assert [e["_time"] for e in early + later] == [shipper.iso(1795000000), shipper.iso(1795100000)]


# ---- the server's side: the play_sql table

def ev(t, band_kills, level=40, kind="quest_kill_pace"):
    bands = [[b, k, [], []] for b, k in band_kills.items()]
    return {"_time": t, "feed": "wow-foreverdb", "kind": kind, "char": CHAR, "level": level,
            "source_id": f"{kind}:{CHAR}:{t}", "ks_bands": json.dumps(bands)}


def build(rows):
    return prep.build(rows, CHAR, None, now=prep.datetime(2026, 11, 28, tzinfo=prep.UTC))


def test_prep_table_one_row_per_band_per_snapshot():
    rows = [ev("2026-11-26T18:00:00Z", {"7": [10, 20, 30]}, level=39, kind="kill_speed"),  # a 0.13.5 shipper's
            ev("2026-11-27T20:00:00Z", {"7": [10, 20, 30], "8": [60, 40]}, level=41),
            ev("2026-11-27T20:00:00Z", {"7": [10, 20, 30], "8": [60, 40]}, level=41)]  # a replay: counted once
    db = build(rows)
    got = db.execute("SELECT band, level_from, level_to, level, in_band, kill_n, capped, quest_kill_pace_s, "
                     "kill_last_s FROM quest_kill_pace ORDER BY t, band").fetchall()
    assert got == [(7, 35, 39, 39, 1, 3, 0, 20.0, 30.0),
                   (7, 35, 39, 41, 0, 3, 0, 20.0, 30.0),
                   (8, 40, 44, 41, 1, 2, 0, 50.0, 40.0)]


def test_a_save_sent_under_both_kinds_counts_once():
    """--backfill after the rename sends the archive's saves again as
    quest_kill_pace: the same save as the 0.13.5 kill_speed one."""
    old = {**ev("2026-11-26T18:00:00Z", {"7": [10, 20]}, kind="kill_speed"), "source_id": f"kill_speed:{CHAR}:abc"}
    new = {**old, "kind": "quest_kill_pace", "source_id": f"quest_kill_pace:{CHAR}:abc"}
    assert build([old, new]).execute("SELECT COUNT(*) FROM quest_kill_pace").fetchone() == (1,)


def test_capped_samples_are_censored():
    """120 s is the addon's cap, "two minutes or more": out of the median and
    the mean, counted in capped; every sample capped is no median."""
    db = build([ev("2026-11-27T20:00:00Z", {"7": [40, 50, 120, 120, 60], "8": [120, 120]})])
    got = db.execute("SELECT band, kill_n, capped, quest_kill_pace_s, kill_mean_s FROM quest_kill_pace "
                     "ORDER BY band").fetchall()
    assert got == [(7, 5, 2, 50.0, 50.0), (8, 2, 2, None, None)]

"""The knowledge base's lifecycle (tools/kb/lifecycle.py): a pass's dated file
folds into the lanes as groups, notes and fact rows (wowstats.kbrows), one
open row per key, a row closes only through `supersedes` into the history,
expired groups leave, the digests keep 8 weeks and a one-line history, stale
rows are re-verified, and the shipped KB is already what the weekly job would
make of it."""

from __future__ import annotations

import copy
import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))

import lifecycle  # noqa: E402
import meta  # noqa: E402
import refresh  # noqa: E402
import researchfacts  # noqa: E402

from wowstats import kbrows  # noqa: E402
from wowstats.analysis import kbschema  # noqa: E402

DATA = ROOT / "data" / "kb"
ALLOW = kbschema.load_allow(DATA / "sources.json")
TODAY = date(2026, 11, 20)
OFFICIAL = "https://us.forums.blizzard.com/en/wow/t/2403040/12"
PRESS = "https://www.wowhead.com/news=1/x"
GUIDE = "https://www.warcrafttavern.com/forever/guides/dungeons/"


def st(i, text, url=GUIDE, typ="guide", conf="medium", day="2026-11-10", **kw):
    return {"id": i, "text": text, "source_url": url, "source_type": typ, "date": day, "confidence": conf,
            "scope": "forever", "last_verified": "2026-11-18", **kw}


def dm(level, quote):
    """A proposed fact: Deadmines' entry level."""
    return {"subject_type": "dungeon", "subject_name": "The Deadmines", "attribute": "level_required", "old": "",
            "new": str(level), "unit": "level", "level_min": 0, "level_max": 0, "modes": "pve",
            "effect": f"Deadmines needs level {level}", "quote": quote}


def lane(name, statements=(), contradictions=(), **kw):
    """A lane in the job's format, its statements folded the way the job folds them."""
    doc = {"schema": 3, "lane": name, "title": name, "about": "", "last_verified": "2026-11-18", "rules": {},
           "contradictions": list(contradictions), "open_questions": [], "groups": {}, "facts": [], "notes": [],
           **kw}
    for s in statements:
        researchfacts.promote(doc, dict(s), name, ALLOW, [])
    return doc


def dated(name, statements=(), contradictions=(), **kw):
    return {"lane": name, "statements": list(statements), "contradictions": list(contradictions),
            "open_questions": [], **kw}


def tree(lanes=(), dated=(), digests=(), history=()):
    return {"lanes": {d["lane"]: d for d in lanes}, "dated": {d["lane"]: d for d in dated},
            "news": {"about": "", "digests": list(digests)}, "history": {"about": "", "weeks": list(history)},
            "community": None}


def ids(t, name, key="groups"):
    if key == "groups":
        return [s["id"] for s in kbrows.statements(t["lanes"][name], date.min)]
    return [r["id"] for r in t["lanes"][name][key]]


DUNGEON = "Wailing Caverns quest items drop for every party member once the boss is down."
MAELSTROM = "Maelstrom Weapon procs 6/7/8/9/10 times per minute by rank, instead of 20 per minute."


def test_a_weekly_pass_folds_into_its_lanes_and_its_file_goes():
    weekly = dated("meta-2026-11-19", [
        st("meta-2026-11-19:n-1", "Dungeon quest items now drop round-robin among party members.", PRESS, "press",
           topic="dungeons", origin="model proposal"),
        st("meta-2026-11-19:n-2", MAELSTROM, PRESS, "press", topic="class balance", **{"class": "Shaman"}),
        st("meta-2026-11-19:n-3", "Might of Stormwind now ends on death for every player.", OFFICIAL, "official",
           "high", topic="world buffs"),
        st("meta-2026-11-19:n-4", "Combat rules: stun diminishing returns now apply to creatures too.", OFFICIAL,
           "official", "high", topic="Combat rules")],
        [st("meta-2026-11-19:n-1:contradiction", "Round-robin. This contradicts dungeons:1.", PRESS, "press",
            contradicts="dungeons:1")],
        digest={"week": "2026-11-19", "from": "2026-11-12", "items": [
            {"id": "digest-2026-11-19:1", "category": "hotfix", "title": "Round-robin", "text": "x",
             "statements": ["meta-2026-11-19:n-1", "dungeons:2"]}]})
    weekly["open_questions"] = [{"id": "meta-2026-11-19:refused-1", "text": "Refused proposal: x (copies)"}]
    refreshed = dated("refresh-2026-11-19", [
        st("refresh-2026-11-19:hotfixes-1", "Deadmines now needs level 17 to enter.", OFFICIAL, "official", "high",
           topic="dungeons", supersedes="dungeons:2", day="2026-11-19",
           facts=[dm(17, "Deadmines now requires level 17")])])
    old = st("dungeons:2", "Deadmines needs level 15.", OFFICIAL, "official", "high",
             facts=[dm(15, "Deadmines requires level 15")])
    t = tree([lane("dungeons", [st("dungeons:1", DUNGEON), old]), lane("class-meta"), lane("raids-endgame"),
              lane("game-rules")], [weekly, refreshed])
    r = lifecycle.run(t, TODAY)
    assert r["folded"] == ["meta-2026-11-19", "refresh-2026-11-19"] and t["folded"] == r["folded"]
    # The replacement goes to the replaced group's lane; the topic picks the others' lanes.
    assert ids(t, "dungeons") == ["dungeons:1", "meta-2026-11-19:n-1", "refresh-2026-11-19:hotfixes-1"]
    assert all("supersedes" not in n and "origin" not in n for n in t["lanes"]["dungeons"]["notes"])
    assert t["lanes"]["class-meta"]["groups"]["meta-2026-11-19:n-2"]["aspect"] == "shift"  # classmeta's shifts
    assert ids(t, "raids-endgame") == ["meta-2026-11-19:n-3"]
    assert ids(t, "game-rules") == ["meta-2026-11-19:n-4"]  # no lane's word: the catch-all
    assert ids(t, "dungeons", "contradictions") == ["meta-2026-11-19:n-1:contradiction"]
    assert [w["week"] for w in t["news"]["digests"]] == ["2026-11-19"]
    assert t["news"]["digests"][0]["items"][0]["statements"] == ["meta-2026-11-19:n-1",
                                                                  "refresh-2026-11-19:hotfixes-1"]
    assert r["refused"] == ["Refused proposal: x (copies)"] and r["superseded"] == ["dungeons:2"]
    # The old value closed on the new statement's day, into the history; the new one is the open row.
    [row] = t["lanes"]["dungeons"]["facts"]
    assert (row["subject"], row["new"], row["valid_until"]) == (kbrows.resolve("dungeon", "The Deadmines"), "17",
                                                                None)
    [gone] = t["research_history"]["facts"]
    assert (gone["new"], gone["valid_until"]) == ("15", "2026-11-19") and r["research_closed"] == [gone["id"]]
    assert kbschema.check_file(t["lanes"]["dungeons"], ALLOW) == []
    assert kbschema.check_file(t["research_history"], ALLOW) == []


def test_one_open_row_per_key_and_a_row_closes_only_through_supersedes():
    """The same value from a second statement is one row naming both; another value on an open row's key is
    refused, listed and kept as a note; a row written by hand with `supersedes` closes the one it names."""
    t = tree([lane("dungeons", [st("dungeons:2", "Deadmines needs level 15.", OFFICIAL, "official", "high",
                                   facts=[dm(15, "Deadmines requires level 15")])])],
             [dated("refresh-2026-11-19", [
                 st("refresh-2026-11-19:a", "Deadmines: level 15.", OFFICIAL, "official", "high", topic="dungeons",
                    facts=[dm(15, "level 15 to enter")]),
                 st("refresh-2026-11-19:b", "Deadmines: level 18.", OFFICIAL, "official", "high", topic="dungeons",
                    facts=[dm(18, "level 18 to enter")])])])
    r = lifecycle.run(t, TODAY)
    d = t["lanes"]["dungeons"]
    [row] = d["facts"]
    assert row["new"] == "15" and row["also_from"] == ["refresh-2026-11-19:a"]
    assert len(r["refused"]) == 1 and "already has an open row" in r["refused"][0]
    [kept] = [n for n in d["notes"] if n.get("from_fact")]
    assert kept["quote"] == "level 18 to enter" and "18" in kept["text"]
    # By hand: a row naming the open one closes it.
    d["facts"].append({**row, "id": "dungeons:hand:1", "new": "18", "valid_from": "2026-11-20",
                       "supersedes": row["id"], "statement": "dungeons:2"})
    d["facts"][-1].pop("also_from")
    r = lifecycle.run(t, TODAY)
    assert [x["id"] for x in d["facts"]] == ["dungeons:hand:1"] and r["research_closed"] == [row["id"]]
    assert t["research_history"]["facts"][0]["valid_until"] == "2026-11-20"
    assert kbschema.check_file(d, ALLOW) == []


def test_a_fact_whose_subject_doesnt_resolve_stays_a_note():
    bad = {**dm(15, "Deadmines requires level 15"), "subject_name": "No Such Dungeon Anywhere"}
    t = tree([lane("dungeons")], [dated("refresh-2026-11-19", [
        st("refresh-2026-11-19:a", "A dungeon needs level 15.", OFFICIAL, "official", "high", topic="dungeons",
           facts=[bad])])])
    lifecycle.run(t, TODAY)
    d = t["lanes"]["dungeons"]
    assert d["facts"] == [] and len(d["notes"]) == 2
    assert "doesn't resolve" in d["notes"][1]["from_fact"]["reasons"][0]
    assert kbschema.check_file(d, ALLOW) == []


def test_a_value_outside_the_vocabulary_leaves_the_fact_a_note_with_why():
    # The schema the model fills has no enums (tools/kb/researchfacts.PROPERTIES): code checks the words.
    for bad, why in (({"attribute": "colour"}, "attribute 'colour'"), ({"modes": "arena"}, "modes ['arena']")):
        t = tree([lane("dungeons")], [dated("refresh-2026-11-19", [
            st("refresh-2026-11-19:a", "A dungeon needs level 15.", OFFICIAL, "official", "high", topic="dungeons",
               facts=[{**dm(15, "Deadmines requires level 15"), **bad}])])])
        lifecycle.run(t, TODAY)
        d = t["lanes"]["dungeons"]
        assert d["facts"] == [] and why in " ".join(d["notes"][1]["from_fact"]["reasons"])


def test_expired_groups_leave_with_their_rows():
    t = tree([lane("dungeons", [
        st("dungeons:2", "New rule."),
        st("dungeons:4", "Hallow's End runs to the first of November.", expires="2026-11-01"),
        st("dungeons:5", "Inside the grace week.", expires="2026-11-15"),
        st("dungeons:6", "Known issue: a cauldron in Razorfen Kraul can trap players.", day="2026-09-01"),
        st("dungeons:7", "Known issue: a door in Gnomeregan stays shut.", day="2026-11-19")])])
    r = lifecycle.run(t, TODAY)
    assert ids(t, "dungeons") == ["dungeons:2", "dungeons:5", "dungeons:7"]
    assert r["expired"] == ["dungeons:4", "dungeons:6"]
    assert {n["statement"] for n in t["lanes"]["dungeons"]["notes"]} == {"dungeons:2", "dungeons:5", "dungeons:7"}
    # A known issue lives 8 weeks unless the next pass sees it again.
    assert t["lanes"]["dungeons"]["groups"]["dungeons:7"]["expires"] == "2027-01-14"
    assert kbschema.expired({"expires": "2026-11-12"}, TODAY) and not kbschema.expired({"expires": "2026-11-13"},
                                                                                      TODAY)


def test_a_contradiction_with_nothing_left_to_contradict_goes():
    t = tree([lane("dungeons", [st("dungeons:1", "Old.", expires="2026-11-01"), st("dungeons:2", "New.")],
                   [st("c:1", "x contradicts dungeons:1", contradicts="dungeons:1"),
                    st("c:2", "y contradicts dungeons:2", contradicts="dungeons:2"), st("c:3", "an imported one")])])
    r = lifecycle.run(t, TODAY)
    assert ids(t, "dungeons", "contradictions") == ["c:2", "c:3"] and r["resolved_contradictions"] == ["c:1"]


def week(day, *items):
    return {"week": day, "from": day, "items": [{"id": f"d-{day}:{i}", **it} for i, it in enumerate(items, 1)]}


def test_digests_keep_eight_weeks_and_a_line_for_older_ones():
    weeks = [week(f"2026-{m:02d}-01", {"category": "patch", "title": f"Patch of month {m}", "date": f"2026-{m:02d}-01"},
                  {"category": "known-issue", "title": "A bug", "date": f"2026-{m:02d}-01"})
             for m in range(1, 12)]
    weeks[0]["items"].append({"category": "event", "title": "Winter raid", "date": "2026-01-01",
                              "event": {"key": "winter-raid", "name": "Winter raid", "starts": "2026-12-09"}})
    weeks[1]["items"] = [{"id": "d:x", "category": "known-issue", "title": "Only a bug", "date": "2026-02-01"}]
    t = tree(digests=weeks, history=[{"week": "2025-12-01", "line": "Older."}])
    r = lifecycle.run(t, TODAY)
    kept = t["news"]["digests"]
    assert [w["week"] for w in kept] == [f"2026-{m:02d}-01" for m in range(11, 3, -1)] + ["2026-01-01"]
    # Past the 8 weeks, only the event still to come stays (wowstats.news shows it).
    assert [it["title"] for it in kept[-1]["items"]] == ["Winter raid"]
    assert r["compacted"] == ["2026-03-01", "2026-02-01", "2026-01-01"]
    lines = t["history"]["weeks"]
    # A week of known issues alone says nothing lasting: no line.
    assert [x["week"] for x in lines] == ["2026-03-01", "2026-01-01", "2025-12-01"]
    assert lines[0]["line"] == "Patch of month 3."
    t["history"]["weeks"] = [{"week": f"2020-{i:03d}", "line": "x"} for i in range(80)]
    lifecycle.window(t, TODAY, lifecycle.new_report())
    assert len(t["history"]["weeks"]) == lifecycle.HISTORY_LINES


def test_a_history_line_stays_short():
    w = week("2026-11-19", *[{"category": "hotfix", "title": f"A fairly long hotfix title number {i}"}
                             for i in range(20)])
    line = lifecycle.history_line(w)
    assert len(line) <= lifecycle.HISTORY_CHARS and line.endswith("more.")


def test_community_keeps_eight_weeks_when_it_is_there():
    t = tree()
    t["community"] = {"weeks": [{"week": f"2026-{m:02d}-01", "items": [{"title": "t"}]} for m in range(1, 12)]}
    lifecycle.window(t, TODAY, lifecycle.new_report())
    assert len(t["community"]["weeks"]) == 8 and t["community"]["weeks"][0]["week"] == "2026-11-01"


class Fetch:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url):
        self.asked.append(url)
        return self.pages.get(url, (0, b""))


class Usage:
    input_tokens, output_tokens, cache_read_input_tokens, cache_creation_input_tokens = 2000, 200, 0, 0


class Client:
    def __init__(self, verdicts):
        self.messages, self.verdicts, self.prompts = self, verdicts, []

    def create(self, **kw):
        self.prompts.append(kw["messages"][0]["content"])

        class R:
            stop_reason, usage = "end_turn", Usage()
            content = [type("B", (), {"type": "text", "text": json.dumps({"verdicts": self.verdicts})})()]
        return R()


def note(i, text, url=GUIDE, last_verified="2026-11-18"):
    return {"id": i, "subject": "game:dungeon_xp", "aspect": "dungeon_tips", "text": text,
            "applies_to": {"classes": [], "specs": [], "levels": None, "modes": ["pve", "pvp"]}, "source_url": url,
            "source_type": "guide", "confidence": "medium", "scope": "forever", "last_verified": last_verified,
            "date": "2026-11-10", "statement": i}


def stale_tree():
    old = {"last_verified": "2026-05-01"}
    notes = [note("d:gone", "A page that is gone.", "https://www.warcrafttavern.com/gone/", **old),
             note("d:holds", "Still true on the page.", GUIDE, **old),
             note("d:wrong", "Now wrong on the page.", GUIDE, **old),
             note("d:unsure", "The page no longer speaks of it.", GUIDE, **old),
             note("d:fresh", "Checked last week.", GUIDE)]
    return tree([lane("dungeons", notes=notes, groups={n["id"]: {} for n in notes})])


def test_stale_rows_are_reverified_by_their_source():
    t = stale_tree()
    fetch = Fetch({"https://www.warcrafttavern.com/gone/": (404, b""),
                   GUIDE: (200, b"<main>Dungeon guide text</main>")})
    client = Client([{"id": "d:holds", "verdict": "holds", "why": ""},
                     {"id": "d:wrong", "verdict": "contradicted", "why": "level 20 now"},
                     {"id": "d:unsure", "verdict": "not_found", "why": ""}])
    r = lifecycle.run(t, TODAY, fetch, client, refresh.Meter(3.0))
    assert ids(t, "dungeons") == ["d:holds", "d:unsure", "d:fresh"]
    assert t["lanes"]["dungeons"]["notes"][0]["last_verified"] == "2026-11-20"
    assert t["lanes"]["dungeons"]["notes"][1]["last_verified"] == "2026-05-01"
    assert set(t["lanes"]["dungeons"]["groups"]) == {"d:holds", "d:unsure", "d:fresh"}
    assert sorted(r["retired"]) == ["d:gone: every source gone", "d:wrong: its source now says otherwise"]
    assert r["reverified"] == ["d:holds"] and r["unverified"] == ["d:unsure"]
    assert len(client.prompts) == 1 and "Dungeon guide text" in client.prompts[0]  # one call per page
    assert "Checked last week." not in client.prompts[0]


def test_a_fact_whose_quote_is_still_on_the_page_holds_without_the_model():
    t = tree([lane("dungeons", [st("dungeons:2", "Deadmines needs level 15.", GUIDE,
                                   facts=[dm(15, "Deadmines requires level 15")])])])
    [row] = t["lanes"]["dungeons"]["facts"]
    row["last_verified"] = "2026-05-01"
    client = Client([])
    r = lifecycle.run(t, TODAY, Fetch({GUIDE: (200, b"<main>Deadmines requires level 15 now.</main>")}), client,
                      refresh.Meter(3.0))
    assert r["quoted"] == [row["id"]] and row["last_verified"] == "2026-11-20" and client.prompts == []


def test_without_a_model_stale_rows_are_kept_and_listed():
    t = stale_tree()
    r = lifecycle.run(t, TODAY, Fetch({GUIDE: (200, b"text")}))
    assert ids(t, "dungeons") == ["d:gone", "d:holds", "d:wrong", "d:unsure", "d:fresh"]
    # A page that didn't answer (0: network, 403, 429) is not a page that's gone.
    assert r["unverified"] == ["d:gone", "d:holds", "d:wrong", "d:unsure"] and r["retired"] == []


def test_one_record_per_line_reads_back_the_same():
    for p in sorted(DATA.rglob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        assert json.loads(lifecycle.dumps(doc)) == doc, p.name
    doc = json.loads((DATA / "research" / "dungeons.json").read_text(encoding="utf-8"))
    text = lifecycle.dumps(doc)
    assert sum(1 for line in text.splitlines() if line.lstrip().startswith('{"id":')) == \
        len(doc["facts"]) + len(doc["notes"]) + len(doc["contradictions"]) + len(doc["open_questions"])


def test_the_shipped_kb_is_what_the_weekly_job_makes_of_it(tmp_path):
    """No dated file, no duplicate, nothing expired or dangling, every file
    in the job's format: running it changes nothing."""
    assert not [p.name for p in (DATA / "research").glob("*.json") if lifecycle.DATED.match(p.stem)]
    t = lifecycle.load(DATA)
    before = copy.deepcopy(t)
    r = lifecycle.run(t, TODAY)
    assert {k: v for k, v in r.items() if v} == {}
    assert t["lanes"] == before["lanes"] and t["news"] == before["news"]
    assert t["research_history"] == before["research_history"]
    for name, doc in t["lanes"].items():
        assert (DATA / "research" / f"{name}.json").read_text(encoding="utf-8") == lifecycle.dumps(doc) + "\n"
    assert (DATA / "news.json").read_text(encoding="utf-8") == lifecycle.dumps(t["news"]) + "\n"


def test_news_json_is_sourced_like_a_lane():
    doc = json.loads((DATA / "news.json").read_text(encoding="utf-8"))
    assert doc["digests"] and len(doc["digests"]) <= lifecycle.DIGEST_WEEKS
    assert kbschema.check_file(doc, ALLOW) == []


def test_the_meta_pass_keeps_an_expiry_only_when_it_is_a_real_day():
    it = {"url": PRESS, "source": "wowhead-news", "source_type": "press", "date": "2026-11-18",
          "max_confidence": "medium", "title": "t", "text": "An item about a weekend bonus."}

    def rec(expires):
        p = {"item": 1, "topic": "levelling", "text": "Bonus experience runs this weekend.", "class": "",
             "aspect": "", "spec": "", "confidence": "medium", "contradicts": "", "why": "", "expires": expires,
             "quote": "a weekend bonus"}
        return meta.to_records([p], [it], ALLOW, "2026-11-23", {}, {"n": 0})[0][0]

    assert rec("2026-11-24")["expires"] == "2026-11-24"
    for bad in ("", "next week", "2026-11-01", "2030-01-01"):
        assert "expires" not in rec(bad), bad


@pytest.mark.parametrize("topic,lane_", [("dungeons", "dungeons"), ("Dungeon quests", "dungeons"),
                                         ("raid attunement", "raids-endgame"), ("PvP honor", "pvp"),
                                         ("Professions", "economy-professions"), ("bags", "levelling"),
                                         ("Combat rules", "game-rules"), ("", "game-rules")])
def test_a_topic_finds_its_lane(topic, lane_):
    assert lifecycle.lane_for({"topic": topic}, lifecycle.LANES) == lane_


def test_a_page_unchanged_since_it_held_is_reverified_without_the_model():
    """2026-11-22: re-verification asks the model only about a page that
    changed since the model last said it holds the statement."""
    body = b"<main>Dungeon guide text</main>"
    t = stale_tree()
    client = Client([{"id": "d:holds", "verdict": "holds", "why": ""},
                     {"id": "d:wrong", "verdict": "holds", "why": ""},
                     {"id": "d:unsure", "verdict": "not_found", "why": ""}])
    memo = {}
    lifecycle.run(t, TODAY, Fetch({GUIDE: (200, body)}), client, refresh.Meter(3.0), memo)
    assert len(client.prompts) == 1 and memo[GUIDE]["ids"] == ["d:holds", "d:wrong"]
    # 120 days on, same page: no call for what held; the one it never confirmed is asked again.
    t = stale_tree()
    client = Client([{"id": "d:unsure", "verdict": "holds", "why": ""}])
    r = lifecycle.run(t, TODAY, Fetch({GUIDE: (200, body)}), client, refresh.Meter(3.0), memo)
    assert sorted(r["unchanged"]) == ["d:holds", "d:wrong"] and r["reverified"] == ["d:unsure"]
    assert len(client.prompts) == 1 and "d:holds" not in json.dumps(client.prompts[0])
    assert memo[GUIDE]["ids"] == ["d:holds", "d:unsure", "d:wrong"]
    # Nothing left to ask: no call at all.
    t = stale_tree()
    client = Client([])
    r = lifecycle.run(t, TODAY, Fetch({GUIDE: (200, body)}), client, refresh.Meter(3.0), memo)
    assert client.prompts == [] and len(r["unchanged"]) == 3
    # The page changed: the model reads it again.
    t = stale_tree()
    client = Client([{"id": i, "verdict": "holds", "why": ""} for i in ("d:holds", "d:wrong", "d:unsure")])
    r = lifecycle.run(t, TODAY, Fetch({GUIDE: (200, b"<main>Rewritten guide</main>")}), client,
                      refresh.Meter(3.0), memo)
    assert len(client.prompts) == 1 and r["unchanged"] == []


def test_a_page_that_failed_to_load_moves_no_hash_and_no_date():
    """Codex review, 2026-11-22: a failed read is never an empty or unchanged
    one. A 503 keeps the memo's hash and every last_verified, with no call."""
    body = b"<main>Dungeon guide text</main>"
    memo = {}
    client = Client([{"id": i, "verdict": "holds", "why": ""} for i in ("d:holds", "d:wrong", "d:unsure")])
    lifecycle.run(stale_tree(), TODAY, Fetch({GUIDE: (200, body)}), client, refresh.Meter(3.0), memo)
    before = copy.deepcopy(memo)
    t = stale_tree()
    client = Client([])
    r = lifecycle.run(t, TODAY, Fetch({GUIDE: (503, b"")}), client, refresh.Meter(3.0), memo)
    assert client.prompts == [] and memo == before and r["unchanged"] == [] and r["reverified"] == []
    assert sorted(r["unverified"]) == ["d:gone", "d:holds", "d:unsure", "d:wrong"]
    assert all(s["last_verified"] == "2026-05-01" for s in t["lanes"]["dungeons"]["notes"][:4])


def test_the_endgame_section_folds_in_and_reopens_by_date():
    """A pass's endgame changes land in data/kb/endgame.json; an older item
    never overrides a newer one; a new raid gets an entry matched by its
    name; the shipped section is schema-valid and in the job's format."""
    shipped = json.loads((DATA / "endgame.json").read_text(encoding="utf-8"))
    assert kbschema.check_file(shipped, ALLOW) == []
    assert (DATA / "endgame.json").read_text(encoding="utf-8") == lifecycle.dumps(shipped) + "\n"
    t = tree()
    t["endgame"] = copy.deepcopy(shipped)
    src = {"source_url": PRESS, "source_type": "press", "confidence": "medium", "scope": "forever",
           "last_verified": "2026-11-30"}
    changes = [
        {"id": "meta-2026-11-30:endgame-1", "key": "molten-core", "name": "Molten Core", "kind": "raid",
         "status": "announced", "opens": "2026-12-16", "statement": "Molten Core unlocks on 16 Dec.",
         "date": "2026-11-29", **src},
        {"id": "meta-2026-11-30:endgame-2", "key": "onyxias-lair", "name": "Onyxia's Lair", "kind": "raid",
         "status": "not-open", "opens": None, "statement": "An old rumour.", "date": "2026-10-01", **src},
        {"id": "meta-2026-11-30:endgame-3", "key": "the-sunken-vault", "name": "The Sunken Vault", "kind": "raid",
         "status": "announced", "opens": "2027-01-13", "statement": "A new raid opens on 13 Jan 2027.",
         "date": "2026-11-29", **src}]
    t["dated"] = {"meta-2026-11-30": {"lane": "meta-2026-11-30", "statements": [], "endgame": changes}}
    r = lifecycle.run(t, date(2026, 11, 30))
    e = t["endgame"]["entries"]
    assert (e["molten-core"]["status"], e["molten-core"]["opens"]) == ("announced", "2026-12-16")
    assert e["molten-core"]["match"] == shipped["entries"]["molten-core"]["match"]  # never the model's
    assert e["onyxias-lair"]["opens"] == "2026-12-09"  # an older item than the entry's
    assert e["the-sunken-vault"]["match"] == {"places": ["The Sunken Vault"]}
    assert kbschema.check_file(t["endgame"], ALLOW) == []
    assert len(r["endgame"]) == 2


def test_a_pass_keeps_a_proposed_fact_only_with_the_pages_own_words():
    page = "Patch notes. Deadmines now requires level 17 to enter."
    rec = {}
    left = researchfacts.attach(rec, {"facts": [dm(17, "Deadmines now requires level 17"),
                                                dm(18, "Deadmines needs level 18"),
                                                dm(17, " ".join(["word"] * 16))]}, page)
    assert left == 2 and [f["new"] for f in rec["facts"]] == ["17"]

"""Every line of an official post ends in a row, a mapping or a reasoned refusal (tools/kb/coverage.py), the
watch follows every Forever thread a Blizzard poster writes in (tools/kb/watch.py), and the 7 Dec 2026
hotfixes reach the answers that name what they changed."""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "kb"))

import allowed  # noqa: E402
import coverage  # noqa: E402
import refresh  # noqa: E402
import watch  # noqa: E402

import web  # noqa: E402
from tests import kbtest  # noqa: E402

FORUM = "https://us.forums.blizzard.com/en/wow"
# The 7 Dec post's shape: a class under a list item, its lines in a nested list (made-up wording).
COOKED = ("<p><strong>December 7, 2026</strong></p><p><strong>Classes</strong></p><ul>"
          "<li><strong>Druid</strong><ul><li>Maul threat is now on a multiplier of 1.2 (was 1.75).</li>"
          "<li>Lacerate weapon damage per stack increased to 20%.</li></ul></li></ul>"
          "<p><strong>Dungeons</strong></p><ul><li>Boss loot now goes only to players present at the kill.</li>"
          "<li><em>Developers’ notes: we will keep watching this closely.</em></li></ul>"
          '<aside class="quote"><p>a player quoted here says many many words</p></aside>')


class Fetch:
    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url):
        self.asked.append(url)
        got = self.pages.get(url)
        return (200, got if isinstance(got, bytes) else json.dumps(got).encode()) if got is not None else (503, b"")


def test_a_post_splits_into_its_lines_headings_apart_and_quotes_left_out():
    lines = coverage.lines_of(COOKED)
    assert "## Druid" in lines and "Maul threat is now on a multiplier of 1.2 (was 1.75)." in lines
    assert not any("player quoted" in ln for ln in lines)
    assert coverage.post_lines(lines) == [
        "Maul threat is now on a multiplier of 1.2 (was 1.75).", "Lacerate weapon damage per stack increased to 20%.",
        "Boss loot now goes only to players present at the kill.",
        "Developers’ notes: we will keep watching this closely."]


def _kb(tmp_path, posts):
    return kbtest.use(tmp_path, {
        "balance.json": {"records": [{"id": "balance:x:lacerate", "quote": "Lacerate weapon damage per stack increased"}]},
        "rules.json": {"rules": {"bear.threat": {"statement": "s"}}},
        "coverage.json": {"posts": posts}})


def test_each_line_needs_a_quote_a_mapping_to_a_record_the_kb_holds_or_a_reason(tmp_path):
    url = f"{FORUM}/t/1/2"
    text = "\n".join(coverage.lines_of(COOKED))
    with _kb(tmp_path, {url: {"lines": 4, "refused": [{"quote": "Developers’ notes: we will", "why": "commentary"}],
                              "mapped": [{"quote": "Maul threat is now", "by": "rule:bear.threat"},
                                         {"quote": "Boss loot now goes", "by": "balance:gone"}]}}):
        # The same post under its slugged URL is the same post (2026-12-08: counted twice).
        problems, table = coverage.check({url: text, f"{FORUM}/t/some-thread/1/2": text, f"{FORUM}/t/1/3": "x"})
    assert list(table) == [url]
    by = {r["line"][:4]: r.get("by") or r.get("refused") for r in table[url]}
    assert by == {"Maul": "rule:bear.threat", "Lace": "balance:x:lacerate", "Boss": None, "Deve": "commentary"}
    assert any("t/1/3 was read but has no entry" in p for p in problems)
    assert any("'balance:gone', which the KB doesn't hold" in p for p in problems)
    assert any('"Boss loot now goes only' in p for p in problems)
    md = coverage.markdown(table)
    assert "**NONE**" in md and "3 of 4 lines accounted for" in md


def test_the_coverage_file_keeps_short_quotes_never_the_post():
    doc = {"posts": {}}
    lines = coverage.lines_of(COOKED)
    coverage.record(doc, "u", "2026-12-08", lines,
                    [{"quote": "Developers’ notes: we will keep watching this closely.", "why": "commentary"},
                     {"quote": "not on the post at all", "why": "x"}],
                    [{"quote": "Maul threat is now on a multiplier of 1.2 (was 1.75).", "by": "rule:a"}])
    e = doc["posts"]["u"]
    assert e["lines"] == 4 and len(e["refused"]) == 1
    assert all(len(r["quote"].split()) <= coverage.QUOTE_KEEP for r in e["refused"] + e["mapped"])


def test_the_gate_checks_the_official_passs_line_reads_only(tmp_path, monkeypatch):
    path = tmp_path / "sources.jsonl"
    monkeypatch.setenv("KB_SOURCES", str(path))
    web.remember(f"{FORUM}/t/7/3", "a\nb", lines=True)
    web.remember(f"{FORUM}/t/wow-forever-beta-development-notes/7/6", "a cited page another pass re-read")
    assert web.line_reads(str(path)) == {f"{FORUM}/t/7/3": "a\nb"}
    assert len(web.remembered(str(path))) == 2


def test_an_entry_under_a_url_is_read_under_its_post_key(tmp_path):
    doc = coverage.load({"posts": {
        f"{FORUM}/t/5/6": {"lines": 3, "refused": [{"quote": "a b", "why": "x"}]},
        f"{FORUM}/t/hotfixes/5/6": {"lines": 3, "mapped": [{"quote": "c d", "by": "rule:a"}]}}})
    assert list(doc["posts"]) == ["us.forums.blizzard.com/5/6"]
    assert doc["posts"]["us.forums.blizzard.com/5/6"]["mapped"] == [{"quote": "c d", "by": "rule:a"}]
    assert coverage.post_key(f"{FORUM}/t/slug/5/6") == coverage.post_key(f"{FORUM}/t/5/6/")


class Stops:
    """A model client whose every answer stops (a refusal): nothing read."""

    class messages:  # noqa: N801 - the SDK's shape
        @staticmethod
        def create(**_):
            return type("R", (), {"usage": {"input_tokens": 1, "output_tokens": 1}, "stop_reason": "refusal",
                                  "content": []})()


def test_a_post_the_model_never_answered_is_not_marked_read(tmp_path, monkeypatch):
    monkeypatch.setenv("KB_SOURCES", str(tmp_path / "s.jsonl"))
    topic = {"posts_count": 1, "last_posted_at": "z", "tracked_posts": [{"post_number": 1}],
             "post_stream": {"posts": [{"post_number": 1, "staff": True, "cooked": COOKED}]}}
    state = {"official": [{"key": "t", "kind": "discourse", "url": f"{FORUM}/t/9.json", "known": ""}]}
    out = refresh.run(["t"], Stops(), Fetch({f"{FORUM}/t/9.json": topic}), 3, "2026-12-08", state)
    assert out["read"] == [] and any("stopped without an answer" in x for x in out["skipped"])
    assert web.line_reads(str(tmp_path / "s.jsonl")) == {} and out["coverage"]["posts"] == {}


def test_refresh_reads_a_threads_tracked_staff_posts_and_their_lines():
    topic = {"posts_count": 7, "last_posted_at": "z", "tracked_posts": [{"post_number": 1}, {"post_number": 537}],
             "post_stream": {"posts": [{"post_number": 1, "staff": True, "cooked": "<p>old</p>"}]}}
    fetch = Fetch({f"{FORUM}/posts/by_number/9/537.json": {"post_number": 537, "staff": True, "cooked": COOKED}})
    lines: dict = {}
    posts, failed = refresh.thread_posts(fetch, f"{FORUM}/t/9.json", json.dumps(topic).encode(), 7, lines)
    assert failed == [] and list(posts) == [537] and lines[537][0] == "## December 7, 2026"
    assert web.official_version("discourse", json.dumps(topic).encode()) == "537 posts, staff"
    assert refresh.read_posts("537 posts, staff") == 537


def test_the_model_sees_known_lines_marked_and_its_skips_become_refusals_or_mappings():
    lines = {20: coverage.lines_of(COOKED)}
    text = refresh.post_text(lines, {coverage.norm("Lacerate weapon damage per stack"): "balance:x"})
    assert "(known) Lacerate weapon damage" in text and "(known) Maul" not in text
    doc = {"posts": {}}
    refresh.post_coverage(lines, f"{FORUM}/t/1", "d", [], [], [
        {"post_number": 20, "quote": "Maul threat is now", "known": "rule:a", "why": "known"},
        {"post_number": 20, "quote": "Developers’ notes: we will", "known": "", "why": "commentary"}], {"rule:a"}, doc)
    e = doc["posts"]["us.forums.blizzard.com/1/20"]
    assert e["mapped"] == [{"quote": "Maul threat is now", "by": "rule:a"}]
    assert e["refused"] == [{"quote": "Developers’ notes: we will", "why": "commentary"}]


def test_a_line_the_model_calls_known_by_its_group_id_is_a_mapping(tmp_path):
    # 8 Dec 2026 (sam-dumont/wow-mcp#733): the model is shown group ids; three lines answered `known` with one fell through.
    with kbtest.use(tmp_path, {"research/pvp.json": {
            "groups": {"pvp:G:1": {}}, "notes": [{"id": "pvp:G:1:n1", "statement": "pvp:G:1", "text": "x"}]}}):
        ids = coverage.kb_ids()
    assert {"pvp:G:1", "pvp:G:1:n1"} <= ids
    doc = {"posts": {}}
    refresh.post_coverage({1: ["A new 15v15 battleground opens."]}, f"{FORUM}/t/2", "d", [], [],
                          [{"post_number": 1, "quote": "A new 15v15 battleground", "known": "pvp:G:1",
                            "why": "known"}], ids, doc)
    assert doc["posts"]["us.forums.blizzard.com/2/1"]["mapped"] == [
        {"quote": "A new 15v15 battleground", "by": "pvp:G:1"}]


def _latest(*topics):
    return {"topic_list": {"topics": list(topics)}}


def test_the_watch_adds_every_thread_a_blue_posted_in_back_to_the_last_scan():
    state = {"official": [{"key": "hotfixes-forum", "kind": "discourse", "url": f"{FORUM}/t/5.json"}],
             "staff_threads": {"forum": FORUM, "category": "wow-forever/346", "max_pages": 5,
                               "known": "2026-12-07T00:00:00Z"}}
    pages = {
        f"{FORUM}/c/wow-forever/346/l/latest.json?page=0": _latest(
            {"id": 5, "first_tracked_post": {"post_number": 20}, "bumped_at": "2026-12-08T01:00:00Z"},
            {"id": 6, "first_tracked_post": {"post_number": 1}, "bumped_at": "2026-12-08T00:00:00Z"},
            {"id": 7, "bumped_at": "2026-12-07T23:00:00Z"}),
        f"{FORUM}/c/wow-forever/346/l/latest.json?page=1": _latest(
            {"id": 8, "first_tracked_post": {"post_number": 254}, "bumped_at": "2026-12-06T23:00:00Z"})}
    fetch = Fetch(pages)
    now = datetime(2026, 12, 8, 9, tzinfo=UTC)
    assert watch.discover_staff_threads(state, fetch, now) == ["forum-6", "forum-8"]
    assert state["official"][-1] == watch.thread_entry(FORUM, 8) and state["staff_threads"]["known"] == \
        "2026-12-08T09:00:00Z"
    assert not any("page=2" in u for u in fetch.asked)  # page 1 reached the last scan
    # A page that fails keeps the last scan's time: tomorrow reads the window again.
    state["staff_threads"]["known"] = "2026-12-01T00:00:00Z"
    assert watch.discover_staff_threads(state, Fetch({}), now) == []
    assert state["staff_threads"]["known"] == "2026-12-01T00:00:00Z"


def test_an_mvp_reply_is_not_a_blue_post():
    # 2026-12-08 (sam-dumont/wow-mcp#694): a name-change thread whose only tracked reply was a support MVP's ("cs-mvp").
    state = {"official": [], "staff_threads": {"forum": FORUM, "category": "c/1", "max_pages": 1,
                                               "known": "2026-12-07T00:00:00Z"}}
    topic = {"posts_count": 40, "last_posted_at": "x"}
    fetch = Fetch({f"{FORUM}/c/c/1/l/latest.json?page=0": _latest(
        {"id": 9, "first_tracked_post": {"group": "cs-mvp", "post_number": 21}, "bumped_at": "2026-12-08T01:00:00Z"},
        {"id": 10, "first_tracked_post": {"group": "cs-mvp", "post_number": 3}, "bumped_at": "2026-12-08T00:30:00Z"},
        {"id": 11, "first_tracked_post": {"group": "community-manager", "post_number": 1},
         "bumped_at": "2026-12-08T00:00:00Z"}),
        f"{FORUM}/t/9.json": {**topic, "tracked_posts": [{"group": "cs-mvp", "post_number": 21}]},
        f"{FORUM}/t/10.json": {**topic, "tracked_posts": [{"group": "cs-mvp", "post_number": 3},
                                                          {"group": "community-manager", "post_number": 30}]}})
    assert watch.discover_staff_threads(state, fetch, datetime(2026, 12, 8, 9, tzinfo=UTC)) == ["forum-10", "forum-11"]
    assert web.official_version("discourse", json.dumps(fetch.pages[f"{FORUM}/t/9.json"]).encode()) == \
        "40 posts, last x"
    assert web.official_version("discourse", json.dumps(fetch.pages[f"{FORUM}/t/10.json"]).encode()) == \
        "30 posts, staff"


def test_a_found_thread_is_unread_in_the_format_every_reader_parses_and_read_first():
    # 2026-12-08 (sam-dumont/wow-mcp#694): found threads kept "" known; the cap stopped the pass before them, and "" reached main.
    entry = watch.thread_entry(FORUM, 7)
    assert entry["known"] == web.UNREAD and refresh.read_posts(web.UNREAD) == 0
    n, what = web.UNREAD.split(" posts, ")
    assert int(n) == 0 and what == "staff"  # the "N posts, staff" official_version writes
    state = {"official": [{"key": "hotfixes", "kind": "page", "known": "a"}, {**entry, "key": "forum-7"}],
             "client_build": {"known": "1"}, "polestar": {"known": "v1"}, "forever_db": {"known": "d1"},
             "addons": [], "foreverdb": {"known": "f"}}
    now = {"official": {"hotfixes": "b", "forum-7": "3 posts, staff"}, "client-build": {}, "polestar": {},
           "forever-db": {}, "addons": {}, "foreverdb": {}}
    assert watch.changes(state, now)["changed_official"] == ["forum-7", "hotfixes"]
    a = {"official": [], "staff_threads": {"forum": FORUM}}
    b = {**a, "official": [{**entry, "known": ""}]}
    assert allowed.json_problems("watch.json", json.dumps(a), json.dumps(b))
    assert allowed.json_problems("watch.json", json.dumps(a), json.dumps({**a, "official": [entry]})) == []


def test_a_short_line_counts_and_only_the_markup_makes_a_heading():
    # sam-dumont/wow-mcp#699: "Berserk talent removed." (3 words, a change) was left out as a heading by its length.
    cooked = ("<h2>Hotfixes</h2><p><strong>Classes</strong></p><ul>"
              "<li><strong>Druid</strong><ul><li>Berserk talent removed.</li><li>Maul fixed.</li></ul></li>"
              "<li>Darkshore<ul><li>A quest item drops more often.</li></ul></li>"
              "<li>Dungeons now open:<ul><li>Ragefire Chasm</li></ul></li>"
              "<li><em>Developers’ notes: more soon.</em></li><li><strong>Rogue:</strong> Evasion is 50%.</li></ul>")
    lines = coverage.lines_of(cooked)
    # A list's intro that says something counts, and so does each item of its list.
    assert coverage.post_lines(lines) == ["Berserk talent removed.", "Maul fixed.", "A quest item drops more often.",
                                          "Dungeons now open:", "Ragefire Chasm", "Developers’ notes: more soon.",
                                          "Rogue: Evasion is 50%."]
    assert [ln for ln in lines if ln.startswith(coverage.STRUCTURAL)] == [
        "## Hotfixes", "## Classes", "## Druid", "## Darkshore"]


def test_the_merge_list_takes_a_new_staff_thread_and_nothing_else():
    a = {"official": [{"key": "x", "kind": "page", "url": "u", "known": "1"}], "staff_threads": {"forum": FORUM}}
    new = json.loads(json.dumps(a))
    new["official"].append({**watch.thread_entry(FORUM, 2438971), "known": "537 posts, staff"})
    path = "watch.json"
    assert allowed.json_problems(path, json.dumps(a), json.dumps(new)) == []
    for bad in ({**watch.thread_entry(FORUM, 1), "url": "https://evil.example/t/1.json"},
                {**watch.thread_entry(FORUM, 1), "extra": 1}, {**watch.thread_entry(FORUM, 1), "key": "x"}):
        b = json.loads(json.dumps(a))
        b["official"].append(bad)
        assert allowed.json_problems(path, json.dumps(a), json.dumps(b)), bad
    assert allowed.kb_document("coverage.json")


def test_the_7_dec_fixes_reach_the_answers_that_name_their_subjects():
    from wow_forever_coach import balance, kbrows

    got = kbrows.official_for(kbrows.answer_subjects({"professions": [{"profession": "Tailoring"}]}))
    assert any("Cenarion Herb Bag" in r[0] and "Mishta" in r[2] for r in got["rows"])
    got = kbrows.official_for(kbrows.answer_subjects({"blocks": [{"quests": [{"quest_id": 4022}]}]}))
    assert any("Black Dragonflight Molt" in r[0] for r in got["rows"])
    assert kbrows.official_for(set()) is None
    rules = balance.block("MAGE", None, 58, ("pve",))["rules"]
    assert any("Bind-on-Pickup" in json.dumps(r) for r in rules)


def test_every_mapping_of_the_audited_posts_names_a_record_the_kb_holds():
    doc, ids = coverage.load(), coverage.kb_ids()
    keys = {f"us.forums.blizzard.com/{p}" for p in ("2403040/20", "2438971/1", "2360696/9", "2360696/10")}
    assert keys <= set(doc["posts"])
    bad = [m["by"] for p in doc["posts"].values() for m in p.get("mapped") or [] if m["by"] not in ids]
    assert bad == []


def test_a_mapping_follows_its_record_when_a_run_closes_or_removes_it():
    # 8 Dec 2026 (sam-dumont/wow-mcp#703): the run superseded refresh-2026-11-20:hotfixes-3 and two mappings still named its note.
    doc = {"posts": {"us.forums.blizzard.com/1/2": {"lines": 3, "refused": [], "mapped": [
        {"quote": "Cultivation now works on Mageroyal", "by": "economy-professions:refresh-2026-11-20:hotfixes-3:n2"},
        {"quote": "Lotus picks two", "by": "game-rules:KB-9:gone:1"},
        {"quote": "Still here", "by": "rule:a"}]}}}
    ids = {"rule:a", "economy-professions:refresh-2026-12-08:hotfixes-2:n1"}
    groups = {"refresh-2026-12-08:hotfixes-2": ["economy-professions:refresh-2026-12-08:hotfixes-2:n1"]}
    alias = {"refresh-2026-11-20:hotfixes-3": "refresh-2026-12-01:x", "refresh-2026-12-01:x": "refresh-2026-12-08:hotfixes-2"}
    assert coverage.dangling(doc, ids)
    moved = coverage.follow(doc, alias, ids, groups, "2026-12-08")
    e = doc["posts"]["us.forums.blizzard.com/1/2"]
    assert [m["by"] for m in e["mapped"]] == ["economy-professions:refresh-2026-12-08:hotfixes-2:n1", "rule:a"]
    assert e["refused"] == [{"quote": "Lotus picks two", "why": "its record game-rules:KB-9:gone:1 left the "
                             "knowledge base on 2026-12-08 and no newer row replaces it"}]
    assert len(moved) == 2 and coverage.dangling(doc, ids) == []
    # The line keeps its cover: the new row by its mapping, the other by its refusal.
    rows = coverage.cover(["Cultivation now works on Mageroyal again.", "Lotus picks two at once now."], {},
                          e["refused"], e["mapped"], ids)
    assert all(r.get("by") or r.get("refused") for r in rows)


def test_an_official_pages_line_reads_are_gated_under_its_url(tmp_path):
    """16 Dec 2026: the gate read forum posts only, so a hotfixes line in neither list passed unseen."""
    url = "https://worldofwarcraft.blizzard.com/en-us/news/24315281"
    text = "\n".join(coverage.lines_of(COOKED))
    with _kb(tmp_path, {url: {"lines": 4, "refused": [{"quote": "Developers’ notes: we will", "why": "commentary"}],
                              "mapped": [{"quote": "Maul threat is now", "by": "rule:bear.threat"}]}}):
        problems, table = coverage.check({url: text})
    assert list(table) == [url] and coverage.post_url(url) == url
    assert problems == [f'coverage: {url}: a line no row, note or reasoned refusal accounts for: '
                        f'"Boss loot now goes only to players present at the kill."']


def test_the_retry_counts_a_line_accounted_for_only_as_the_gate_will():
    """16 Dec 2026 (sam-dumont/wow-mcp#940): the retry took a short proposal quote, a skip without a reason and a `known` id the
    KB doesn't hold as accounted for; the entry and the gate didn't, and two hotfix lines were never asked again."""
    url = "https://worldofwarcraft.blizzard.com/en-us/news/24315281"
    lines = {0: ["Updated Skonk's list to be readable by everyone going on the quest.",
                 "All stat-increase Elixirs with a 30-minute duration last 1 hour.",
                 "Fixed a made-up lantern that could be looted twice.",
                 "Mana Tide Totem now grants 25% increased Mana.",
                 "Ruinous Blight periodic damage inflicted reduced by 15%."]}
    props = [{"quote": "Skonk's list"},  # under QUOTE_MIN_WORDS: covers nothing once folded
             {"quote": "Ruinous Blight periodic damage inflicted"}]
    skipped = [{"quote": "stat-increase Elixirs with a", "known": "nope:1", "why": "known"},
               {"quote": "made-up lantern that could", "known": "", "why": ""},
               {"quote": "Mana Tide Totem now grants", "known": "", "why": "a reason"}]
    left = refresh.uncovered(lines, props, skipped, {}, {}, url, posts=None, ids={"rule:a"})
    assert left == {0: lines[0][:3]}
    doc = {"posts": {}}
    refresh.post_coverage(lines, url, "d", [], [], skipped, {"rule:a"}, doc, posts=None)
    assert doc["posts"][url]["refused"] == [{"quote": "Mana Tide Totem now grants", "why": "a reason"}]

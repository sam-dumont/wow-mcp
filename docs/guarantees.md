# What the pipeline guarantees

**For:** contributors.

Each guarantee is a property test in [`tests/invariants/`](../tests/invariants/), run on made-up histories (`tests/degraded.py`, `tests/invariants/histories.py`). A failing property is a product bug, never a reason to loosen the test.

## The guarantees

1. Server lost, PC kept: `--replay` gives the same events and prepared facts (`test_restore.py`).
2. `sent/` lost too: `--reextract` dates every event as the live run did, from a 0.7.0+ archive (`test_restore.py`).
3. Batch count, order or delay changes no prepared fact or metric answer (`test_arrival.py`).
4. A batch sent twice changes no total (`test_arrival.py`).
5. Records on the same millisecond keep the Recorder's order: chunk, then index, as numbers (`test_arrival.py`).
6. Every ratio reads numerator and denominator over the same eligible rows (`test_paired.py`).
7. A cut list says `more`; a store that fails gives an error, never a partial answer (`test_incomplete.py`).
8. The page and the MCP give the same numbers, in any timezone and for any tenant (`test_consumers.py`).
9. Sessions, levels, days and ranges follow the time rules below (`test_time_rules.py`, `tests/test_timebounds.py`).
10. A finding judged under other definitions, data or settings is marked "to revalidate" with the reason (`test_definitions.py`, `test_semantic_reads.py`).
11. A crash at any crash point loses no event and stores none twice in another form (`test_crash.py`).
12. `/ingest` stores an upload whole or not at all; the shipper's files reach the disk before they count (`test_crash.py`, `test_durability.py`).
13. A snapshot sent again keeps its observation time (`test_evidence.py`).
14. An approximately dated snapshot never replaces an exact one; a half Battle.net read never replaces a whole one (`test_evidence.py`).
15. Two conflicting snapshots on one second give the same answer in either order (`test_evidence.py`).
16. A snapshot missing a part doesn't erase that part from an earlier one (`test_evidence.py`).
17. What no snapshot says stays `null`, never 0 or empty (`test_evidence.py`).
18. Partial snapshots after a complete one keep each part with its own time (`test_snapshot_parts.py`).
19. An archive that doesn't answer gives `ArchiveUnavailable`, never the recent days as the whole history (`test_archive.py`).
20. `--replay` on a damaged `sent/` file sends every whole member, names the damage, exits 1 (`test_sent_damage.py`).
21. A definition change never adds weight to a finding; only new source events do (`test_definitions.py`).
22. A nudge citing a finding to revalidate, doubtful or gone is held on every reader (`test_dependents.py`).
23. Deaths per level reads deaths and levels over the same whole levels (`test_deaths_per_level.py`).
24. Each per-grain view matches `query_metric` for the same metric, one row per key (`test_views.py`).
25. A finding's text says only numbers its query gives: placeholders or declared `constants` (`test_prose_numbers.py`, `analysis/test_pct_units.py`, `analysis/test_kept_render.py`).

## Crash points

Guarantee 11 kills the shipper at each step and restarts it:

| Crash point | On restart |
|---|---|
| Spool written, before `state.json` | Same events, same `source_id`, kept once |
| Mid-upload | Server stores nothing; the spool goes again |
| After the store, before the 200 | Same lines again; queries count each once |
| After the 200, before the checkpoint | Same lines again |
| Mid-append to `sent/` | The lines go again; `--replay` skips the cut member and exits 1 |
| Mid-write of `state.json` | Temp file plus rename: the old one is whole |
| `state.json` cut on disk | Goes on from `state.json.prev` |

## What the crash tests prove

They kill or fail I/O at the points above and check the fsync and rename order (`test_durability.py`).

They don't prove:

- a real power cut (one process, healthy disk);
- the drive's write cache (macOS asks for `F_FULLFSYNC`; Linux and Windows trust fsync);
- filesystem bugs or a share that refuses to flush a folder;
- Windows folder flushes (Python can't; the renames rely on NTFS and `os.replace`).

## Time rules

One module holds the edges: [`wow_forever_coach/timebounds.py`](../wow_forever_coach/timebounds.py).

| Rule | Value |
|---|---|
| Windows | Half-open `[start, end)`. A level is `[ding, next ding)` |
| Sessions | Closed `[first record, last record]`. Over 330 s without a record ends one; exactly 330 continues |
| State at a time | The latest written at or before it |
| Durations | Real seconds, DST ignored |
| Days | Local (`WOW_TIMEZONE`, Europe/Brussels), 00:00 included to next 00:00 excluded |
| Weeks | ISO, Monday 00:00 local |
| `query_metric` ranges | `since` included; `until` as a date includes the whole day |
| Offline time | Counts nowhere |

The page and the MCP answer in UTC; only the analysis groups by `WOW_TIMEZONE`.

## Every consumer, every guarantee

Consumers: full view, public view, `/zogzog/`, MCP tools, server analysis, nightly recheck, exporter readers. Each guarantee below holds on each of them, or doesn't apply. Cells no other test covers are in [`tests/invariants/test_matrix.py`](../tests/invariants/test_matrix.py).

| Guarantee | Main tests |
|---|---|
| Freshness shown | `test_coverage_browser.py`, `test_prebuilt.py`, `test_matrix.py` |
| Unknown is not zero | `test_coverage.py`, `test_matrix.py` |
| Coverage attached | `test_coverage.py`, `test_coverage_static.py` |
| Source order kept | `test_zone_time.py`, `invariants/test_arrival.py` |
| Paired eligibility | `test_layer_pages.py`, `invariants/test_paired.py`, `invariants/test_deaths_per_level.py` |
| Completeness | `invariants/test_incomplete.py`, `test_bounded_reads.py`, `test_publish.py` |
| Same config as the UI | `invariants/test_consumers.py`, `test_mcp_weights.py` |
| Tenant permissions | `test_tenancy.py`, `test_public_view.py`, `test_publish.py` |
| Views per grain | `invariants/test_views.py` |

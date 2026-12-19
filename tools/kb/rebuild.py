"""Every static data file built from an outside source, and how to build it
again: the one list (EXPORTS) the daily refresh, route-reference.yml and the
docs read. A new exporter goes here, nowhere else, and the daily run picks
it up.

    python3 tools/kb/rebuild.py run --polestar /tmp/polestar          # every daily export, in order
    python3 tools/kb/rebuild.py run --polestar /tmp/polestar --inputs forever-db   # those that read it
    python3 tools/kb/rebuild.py run --polestar /tmp/polestar --check  # exit 1 when a committed file differs
    python3 tools/kb/rebuild.py list                                  # the table docs/kb.md shows

The checkouts are tools/kb/checkout.py's: Polestar at tools/polestar-tag
(`{polestar}`: the route and gear references, Polestar's own planner on the
forever-db its addon carries) and the same with forever-db's own release at
tools/forever-db-tag (`{latest}`: every other export that reads forever-db).
Other pinned inputs (the cMaNGOS dump,
the WoWSims Exporter addon at the release the KB's watch.json knows) are
fetched into `--work` when an export needs them.

The daily watch (tools/kb/versions.sh, kb-refresh.yaml) reruns every
`daily` export once a day after the version kinds moved their pins (owner,
2026-11-25: "a daily rebuild of static files"), so what ships is always
the newest of each source and a file that drifted from its exporter is
rebuilt too. Each export is deterministic: the same inputs give the same
bytes, so a day where nothing moved makes no commit and no PR.

An export that isn't `daily` says why in `manual`: it needs something CI
doesn't have (a game client's hotfix cache, research rosters), and a person
reruns it with the command in its module's docstring.

`inputs` are the watch kinds (tools/kb/watch.py) whose move changes the
file; `--inputs` runs only those, for a kind's own commit. ForeverDB.net's
two exports have no pinned version to rerun at (its manifest only serves
the newest data): tools/kb/bump.py foreverdb runs them from its checked
download (`{files}`), never `run`.

Stdlib only (the KB's api, wowstats.kb.api, for the WoWSims Exporter's release).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import checkout  # noqa: E402 - tools/kb/checkout.py

ROOT = Path(__file__).resolve().parents[2]
PY = ("uv", "run", "--frozen", "python")
# Polestar's planner, run for every race and class, holds every run's timeline until it sums them: about 1.9 GB
# of heap at v0.5.0.1, at Node's default ceiling on the runners (about 2 GB); 4 GB fits their 7 GB. On 15 Dec
# 2026 the watch's daily rebuild and the v0.5.0.2 export both ran out of memory there, so the rebuild left
# forever-reference behind the new ForeverDB data and the watch PR failed its own check.
NODE = ("node", "--max-old-space-size=4096")


@dataclass(frozen=True)
class Export:
    name: str
    # placeholders: {polestar} {latest} {fdb} {work} {lua} {cmangos} {wowsims} {notes} {codex} {files}
    cmd: tuple[str, ...]
    outputs: tuple[str, ...]
    inputs: tuple[str, ...]  # watch kinds whose move changes the outputs
    doc: str  # where the export is described
    manual: str = ""  # why a person runs it, not the daily job
    needs: tuple[str, ...] = field(default=())  # fetched inputs beyond the checkout: cmangos, wowsims, notes, codex
    reads: tuple[str, ...] = field(default=())  # other exports' outputs it reads: rerun when one moves

    @property
    def daily(self) -> bool:
        return not self.manual and "{files}" not in self.cmd


# In the order they run. `reads` names the other outputs an export reads:
# when one of them moves in a run, the export runs again. The route
# reference and the dungeon wings read each other (the trips' wings, the
# wings' trips), so a forever-db that moves one moves the other on the next
# pass: `run` goes round until a pass moves nothing (2026-11-25, forever-db
# 2026.11.2: a second pass took quest 5089 off Lower Blackrock Spire's page).
EXPORTS: tuple[Export, ...] = (
    Export("forever-reference", (*PY, "tools/forever_reference/export.py", "--polestar", "{latest}",
                                 "--forever-db-cache", "{fdb}"),
           ("data/forever-reference.json",), ("polestar", "forever-db", "client-build", "foreverdb"),
           "docs/forever-reference.md", reads=("data/gear-reference.json",)),
    Export("dungeon-quests", (*PY, "tools/dungeon_quests/export.py", "--polestar", "{latest}",
                              "--forever-db-cache", "{fdb}"),
           ("data/dungeons/quests.json",), ("polestar", "forever-db", "client-build"), "docs/dungeon-xp.md",
           reads=("data/forever-reference.json",)),
    Export("route-reference",
           (*NODE, "tools/route_reference/export.mjs", "--polestar", "{polestar}", "--lua", "{lua}"),
           ("data/route-reference.json",), ("polestar", "client-build"), "docs/route-reference.md",
           reads=("data/forever-reference.json", "data/dungeons/quests.json", "data/dungeons/wings.json")),
    # Where each quest starts, ends and is worked, for the `quests` tool: the route reference's giver points
    # first, so it runs after them (and again when the route reference moves).
    Export("quest-places", (*PY, "tools/quest_places/export.py", "--polestar", "{latest}",
                            "--forever-db-cache", "{fdb}"),
           ("data/quest-places.json.gz",), ("polestar", "forever-db", "client-build"), "docs/kb.md",
           reads=("data/route-reference.json", "data/forever-reference.json")),
    Export("gear-reference", (*NODE, "tools/gear_reference/export.mjs", "--polestar", "{polestar}", "--lua", "{lua}"),
           ("data/gear-reference.json",), ("polestar",), "docs/route-reference.md"),
    Export("kb-reference", (*PY, "tools/kb/export.py", "--polestar", "{latest}"),
           ("data/kb-reference.json.gz",), ("polestar", "forever-db"), "docs/kb.md"),
    Export("class-reference", (*PY, "tools/class_reference/export.py", "--polestar", "{polestar}"),
           ("data/class-reference.json",), ("polestar", "client-build"), "docs/kb.md"),
    # The same wago.tools tables at the build class-reference read: daily, so a client build that moves
    # class-reference moves it in the same PR (2026-12-05: #533 took build 71309 without it, and its
    # --check, in the tests, refused the PR).
    Export("spell-cooldowns", (*PY, "tools/class_reference/cooldowns.py"), ("data/spell-cooldowns.json",),
           ("client-build",), "docs/kb.md", reads=("data/class-reference.json",)),
    # Mana costs and cast times at class-reference's build, which the client-build kind moves: daily like
    # spell-cooldowns (2026-12-10: run by hand only, it sat at 71309 while class-reference took 71346).
    Export("spell-costs", (*PY, "tools/class_reference/costs.py"), ("data/spell-costs.json",),
           ("client-build",), "tools/class_reference/costs.py", reads=("data/class-reference.json",)),
    # Races, racials and bags for a new alt (class_guide's `alt`), at class-reference's build too.
    Export("alt-reference", (*PY, "tools/class_reference/alt_reference.py"), ("data/alt-reference.json",),
           ("client-build",), "tools/class_reference/alt_reference.py",
           reads=("data/class-reference.json", "data/craft-reference.json")),
    # Both read the prices and levels Polestar v0.4.4's guides dropped from the pinned notes
    # (tools/polestar_notes.py, `notes`), behind the release's own; the craft export reads the
    # release's Codex (tools/polestar_codex.py, `codex`) before them, for what the guides buy.
    Export("trainers", (*PY, "tools/trainers/export.py", "--polestar", "{polestar}", "--lua", "{lua}",
                        "--notes", "{notes}"),
           ("data/trainers-reference.json",), ("polestar",), "docs/kb.md", needs=("notes",)),
    # Polestar's profession guides and the client tables at the watched build, the hotfix cache's rows over
    # them (data/client-hotfixes.json): it moves with Polestar and with the client build. It read
    # data/game-items.json's build (#267), a manual export, and stayed at 71139 while the watch took 71346
    # with the 8 December reagent cuts (2026-12-10).
    Export("craft-reference", (*PY, "tools/craft_reference/export.py", "--polestar", "{polestar}", "--lua", "{lua}",
                               "--codex", "{codex}", "--notes", "{notes}"),
           ("data/craft-reference.json",), ("polestar", "client-build"), "tools/craft_reference/export.py",
           needs=("codex", "notes")),
    # The flight paths (client TaxiNodes, TaxiPath) and the profession patterns' vendors (the release's Codex):
    # docs/design/coaching.md decision 4.
    Export("travel-reference", (*PY, "tools/travel_reference/export.py", "--codex", "{codex}"),
           ("data/travel-reference.json",), ("polestar", "client-build"), "docs/kb.md", needs=("codex",)),
    # Polestar's Codex drop rows for ForeverDB's boss drops (data/foreverdb/item-sources.json, which
    # moves with the `foreverdb` kind), the gear advice's cross-check (wowstats.gear.refdata.codex_over);
    # instance keys become maps through the route reference.
    Export("codex-drops", (*PY, "tools/codex_drops/export.py", "--codex", "{codex}"),
           ("data/codex-drops.json",), ("polestar", "foreverdb"), "tools/codex_drops/export.py", needs=("codex",),
           reads=("data/route-reference.json",)),
    # Where each profession reagent drops (wowstats.farm): the Codex's drop rows, Polestar's loot recordings at
    # the same tag (data/codex/recorded.json: drops the Codex leaves out, Ironweb Spider Silk in Western
    # Plaguelands) and ForeverDB's boss loot. Run by hand only until 16 Dec 2026, it sat at v0.4.4.2.
    Export("farm-reference", (*PY, "tools/farm_reference/export.py", "--codex", "{codex}", "--polestar", "{polestar}"),
           ("data/farm-reference.json",), ("polestar", "foreverdb"), "tools/farm_reference/export.py",
           needs=("codex",), reads=("data/craft-reference.json",)),
    Export("dungeon-wings",
           (*PY, "tools/dungeon_wings/export.py", "--cmangos", "{cmangos}", "--polestar", "{latest}"),
           ("data/dungeons/wings.json",), ("polestar", "forever-db"), "docs/dungeon-xp.md", needs=("cmangos",),
           reads=("data/forever-reference.json", "data/route-reference.json")),
    Export("wowsims-talents", (*PY, "tools/wowsims_talents.py", "{wowsims}", "{sim}"),
           ("data/wowsims-talents.json",), ("addons",), "docs/reference/addons.md", needs=("wowsims", "sim")),
    Export("foreverdb-sources", (*PY, "-I", "tools/foreverdb_sources/export.py", "--files", "{files}"),
           ("data/foreverdb/item-sources.json",), ("foreverdb",), "data/foreverdb/README.md"),
    Export("foreverdb-weights", (*PY, "-I", "tools/foreverdb_weights/export.py", "--files", "{files}"),
           ("data/foreverdb-weights.json",), ("foreverdb",), "data/foreverdb/README.md"),
    # The three that read a game client's hotfix cache (DBCache.bin at the watched build): rerun them together
    # when the watch takes a build, the client logged in at it. Until then they keep their build, the rest lands,
    # and data_status and the watch's issue name them (wowstats.dataversions.lagging, tools/kb/watch.py lag_issue).
    Export("game-items", (*PY, "tools/game_items/export.py", "--dbcache", "<DBCache.bin>"),
           ("data/game-items.json",), ("client-build",), "tools/game_items/export.py",
           manual="needs a Forever client's hotfix cache (DBCache.bin, same build): without it about half of "
                  "Forever's changed items keep their old numbers"),
    Export("item-sets", (*PY, "tools/game_items/sets.py", "--dbcache", "<DBCache.bin>"),
           ("data/item-sets.json",), ("client-build",), "tools/game_items/sets.py",
           manual="needs a Forever client's hotfix cache (DBCache.bin, same build): set bonuses are hotfixed"),
    Export("client-hotfixes", (*PY, "tools/client_hotfixes/export.py", "--dbcache", "<DBCache.bin>"),
           ("data/client-hotfixes.json",), ("client-build",), "tools/client_hotfixes/export.py",
           manual="needs a Forever client's hotfix cache (DBCache.bin, same build): the hotfixed rows the daily "
                  "exports lay over wago.tools' tables (recipe reagents)"),
    Export("battlenet-look", (*PY, "tools/battlenet_look/export.py", "--retail", "<build>", "--forever", "<build>"),
           ("data/battlenet-look.json",), (), "tools/battlenet_look/export.py",
           manual="pinned at a retail and a Forever build named in the file; Battle.net's look ids only move "
                  "with the retail game"),
    Export("dungeon-xp", (*PY, "tools/dungeon_xp/export.py", "--cmangos", "{cmangos}", "--rosters", "<rosters>"),
           ("data/dungeons/kill-xp.json", "data/dungeons/forever-spawns/forever-spawns.json"), (),
           "docs/dungeon-xp.md", manual="reads research rosters that aren't in the repository"),
    Export("model3d-dbd", (*PY, "tools/model3d_dbd.py", "<WoWDBDefs/definitions>"), ("data/dbd/",), (),
           "tools/model3d_dbd.py", manual="table layouts for the 3D view, from a WoWDBDefs checkout; they only "
                                          "move with a new client layout, which the 3D tests catch"),
)

CMANGOS = "https://github.com/cmangos/classic-db/raw/{commit}/{file}"
WOWSIMS = "https://github.com/{repo}"


def select(inputs: list[str] | None = None) -> list[Export]:
    """The daily exports, those reading one of `inputs` when given."""
    return [e for e in EXPORTS if e.daily and (not inputs or set(inputs) & set(e.inputs))]


def outputs(daily_only: bool = False) -> list[str]:
    return [o for e in EXPORTS if e.daily or not daily_only for o in e.outputs]


def _pins(path: Path) -> dict[str, str]:
    """A module's top-level string constants, read without importing it: every
    exporter is a module named `export`, and importing one by that name
    shadows the next."""
    import ast  # noqa: PLC0415

    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {t.id: n.value.value for n in tree.body if isinstance(n, ast.Assign)
            and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
            for t in n.targets if isinstance(t, ast.Name)}


def fetch_cmangos(work: Path) -> Path:
    pin = _pins(ROOT / "tools" / "dungeon_xp" / "export.py")
    dxp = type("Pin", (), {"CMANGOS_COMMIT": pin["CMANGOS_COMMIT"], "CMANGOS_FILE": pin["CMANGOS_FILE"]})
    out = work / f"cmangos-{dxp.CMANGOS_COMMIT[:12]}.sql.gz"
    if not out.exists():
        req = urllib.request.Request(CMANGOS.format(commit=dxp.CMANGOS_COMMIT, file=dxp.CMANGOS_FILE),
                                     headers={"User-Agent": "wow-mcp data export"})
        with urllib.request.urlopen(req, timeout=300) as r:
            out.write_bytes(r.read(64 << 20))
    return out


def fetch_wowsims(work: Path) -> Path:
    """WoWSims Exporter at the release the KB's watch.json knows (the addons kind moves it)."""
    sys.path.insert(0, str(ROOT))
    from wowstats.kb import api  # noqa: PLC0415

    addon = next(a for a in api.document("watch.json")["addons"] if a["name"] == "WoWSims Exporter")
    out = work / f"wowsims-{addon['known']}"
    if not out.exists():
        subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", addon["known"],
                        WOWSIMS.format(repo=addon["repo"]), str(out)], check=True)
    return out


def fetch_sim(work: Path) -> Path:
    """Fetch the exact revision used by the item-effect and talent exporters."""
    pin = (ROOT / "tools/item_effects/wowsims-forever-commit").read_text().strip()
    out = work / f"forever-{pin}"
    if not out.exists():
        with tempfile.TemporaryDirectory(dir=work) as tmp:
            repo = Path(tmp) / "sim"
            subprocess.run(["git", "init", "-q", "--bare", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "fetch", "-q", "--depth=1",
                            "https://github.com/wowsims/forever.git", pin], check=True)
            repo.rename(out)
    return out


def fetch_notes(work: Path) -> Path:
    """Polestar's guide packs at tools/polestar_notes.py's pinned tag, checked against their SHA-256s."""
    sys.path.insert(0, str(ROOT / "tools"))
    import polestar_notes  # noqa: PLC0415

    return polestar_notes.fetch(work)


def fetch_codex(work: Path) -> Path:
    """Polestar's release zip at tools/polestar-tag (its Codex), checked against the release's SHA256SUMS."""
    sys.path.insert(0, str(ROOT / "tools"))
    import polestar_codex  # noqa: PLC0415

    return polestar_codex.fetch(work)


FETCH = {"sim": fetch_sim, "cmangos": fetch_cmangos, "wowsims": fetch_wowsims,
         "notes": fetch_notes, "codex": fetch_codex}


def command(e: Export, values: dict[str, str]) -> list[str]:
    return [part.format(**values) for part in e.cmd]


PASSES = 4


def _digest(root: Path, paths: tuple[str, ...]) -> tuple[str, ...]:
    out = []
    for rel in paths:
        p = root / rel
        out.append(hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "")
    return tuple(out)


def run(exports: list[Export], polestar: Path, lua: str, work: Path, check: bool = False) -> int:
    """Check a disposable copy of the working files, including uncommitted inputs."""
    if not check:
        return _build(exports, polestar.resolve(), lua, work.resolve(), ROOT)
    with tempfile.TemporaryDirectory(prefix="wow-rebuild-check-") as tmp:
        tree = Path(tmp)
        paths = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                                        cwd=ROOT)
        for name in os.fsdecode(paths).split("\0"):
            src = ROOT / name
            if name and src.is_file():
                dest = tree / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
        # The copy has no .git, so it cannot build the KB from data/kb.lock's git pin: build it here and hand
        # the copy the file (same pin and changes, so the copy keeps it as is).
        if (ROOT / "data" / "kb.lock").is_file():
            out = subprocess.check_output([*PY, "-m", "wowstats.kb", "materialize"], cwd=ROOT, text=True)
            kb = Path(json.loads(out.strip().splitlines()[-1])["path"]).resolve()
            (tree / kb.relative_to(ROOT)).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(kb, tree / kb.relative_to(ROOT))
        return _build(exports, polestar.resolve(), lua, work.resolve(), tree, compare=ROOT)


def _build(exports: list[Export], polestar: Path, lua: str, work: Path, root: Path, compare: Path | None = None) -> int:
    work.mkdir(parents=True, exist_ok=True)
    # {polestar}: the addon's checkout, for Polestar's own planner and rules;
    # {latest}: the overlay with forever-db's own release (tools/kb/checkout.py).
    values = {"polestar": str(polestar), "latest": str(checkout.overlay_path(polestar)), "lua": lua,
              "fdb": str(work / "forever-db"), "work": str(work)}
    ran: list[Export] = []
    todo = list(exports)
    for n in range(PASSES):
        moved: set[str] = set()
        for e in todo:
            print(f"rebuild: {e.name}" + (f" (pass {n + 1})" if n else ""), flush=True)
            for need in e.needs:
                if need not in values:
                    values[need] = str(FETCH[need](work))
            before = _digest(root, e.outputs)
            r = subprocess.run(command(e, values), cwd=root, capture_output=True, text=True)
            if r.returncode:
                sys.stderr.write((r.stdout or "")[-2000:] + (r.stderr or "")[-2000:])
                last = ((r.stderr or "").strip() or (r.stdout or "").strip() or f"exit {r.returncode}").splitlines()[-1]
                print(f"rebuild: {e.name} failed ({last[:200]})", file=sys.stderr)
                return 1
            if _digest(root, e.outputs) != before:
                moved |= set(e.outputs)
            ran += [e] if e not in ran else []
        todo = [e for e in select() if moved & set(e.reads)]
        if not todo:
            break
    else:
        print(f"rebuild: still moving after {PASSES} passes: {', '.join(e.name for e in todo)}", file=sys.stderr)
        return 1
    if compare is None:
        return 0
    differ = False
    for export in ran:
        for path in export.outputs:
            if _digest(root, (path,)) != _digest(compare, (path,)):
                print(f"::error::{path} is not what {export.name} builds from these inputs: "
                      f"rerun it ({export.doc}) and commit the result")
                sys.stdout.writelines(_diff_head(compare / path, root / path))
                differ = True
    return int(differ)


def _diff_head(old: Path, new: Path, n: int = 80) -> list[str]:
    """The first lines of what moved, so a red check says what without a rerun."""
    import difflib
    import gzip

    def lines(p: Path) -> list[str]:
        if not p.is_file():
            return []
        raw = p.read_bytes()
        raw = gzip.decompress(raw) if p.suffix == ".gz" else raw
        return raw.decode("utf-8", errors="replace").splitlines(keepends=True)

    out = list(difflib.unified_diff(lines(old), lines(new), "committed", "rebuilt", n=1))
    return [ln[:300] + ("\n" if len(ln) > 300 else "") for ln in out[:n]]


def table() -> str:
    rows = ["| Export | Writes | Moves with | Daily |", "|---|---|---|---|"]
    for e in EXPORTS:
        how = "yes" if e.daily else ("with its kind (tools/kb/bump.py foreverdb)" if "{files}" in e.cmd
                                     else f"no: {e.manual}")
        rows.append(f"| {e.name} | {', '.join(f'`{o}`' for o in e.outputs)} | {', '.join(e.inputs) or '-'} | {how} |")
    return "\n".join(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="what", required=True)
    r = sub.add_parser("run")
    r.add_argument("--polestar", type=Path, required=True, help="tools/kb/checkout.py's checkout")
    r.add_argument("--lua", default="lua5.4")
    r.add_argument("--work", type=Path, default=Path("/tmp/wow-mcp-rebuild"), help="where fetched inputs go")
    r.add_argument("--inputs", nargs="*", metavar="KIND", help="only the exports that read these watch kinds")
    r.add_argument("--check", action="store_true",
                   help="exit 1 when a committed file differs; leaves the tree as it was")
    sub.add_parser("list")
    sub.add_parser("outputs")
    a = ap.parse_args(argv)
    if a.what == "list":
        print(table())
        return 0
    if a.what == "outputs":
        print("\n".join(outputs(daily_only=True)))
        return 0
    return run(select(a.inputs), a.polestar, a.lua, a.work, a.check)


if __name__ == "__main__":
    raise SystemExit(main())

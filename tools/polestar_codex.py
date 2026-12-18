"""Polestar's Codex, from the release zip at tools/polestar-tag: what vendors ask for vendor goods and
recipe patterns.

The Codex (`Polestar_Codex/*.lua`) is built into the release zip only; the git tree at the tag has no
copy. Each item record lists its sources; a vendor source is `v<npc>,<copper>,<limited>,<from>`, the
copper being the client's ItemSparse BuyPrice for one vendor stack, and a recipe item's record carries
the skill it asks (fields 6 and 7: skill line, rank). The format is Polestar/Lookup/Codex.lua's
(decodeItem, SOURCE). Polestar v0.4.4's guides stopped writing these prices in their notes; the Codex
has carried them all along (v0.4.3.1 to v0.4.4.1, the same values).

The zip is fetched once into --work from the release (no credential), checked against the release's
SHA256SUMS, and read with zipfile: nothing is extracted or run.

    python3 tools/polestar_codex.py /tmp/work      # -> /tmp/work/Polestar-<version>.zip

Stdlib only.
"""

from __future__ import annotations

import hashlib
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = "https://github.com/fitzforge/polestar/releases/download/{tag}/{name}"
GROUPS = ("item", "recipe")  # Codex.lua ITEM_GROUPS that hold vendor goods and patterns
REGISTER = re.compile(r'C\.Register\("(\w+)", "((?:[^"\\]|\\.)*)", "((?:[^"\\]|\\.)*)"')
NAMES = re.compile(r'C\.Register\("(\w+)", "((?:[^"\\]|\\.)*)"')  # a group's names blob (its records may be nil)
FILES = re.compile(r"Polestar_Codex/(?:Items\d+|Recipes\d+)\.lua")
MAX_MEMBER = 32 << 20  # the largest Codex file is 1.7 MB (v0.4.4.1)


def tag() -> str:
    return (ROOT / "tools" / "polestar-tag").read_text(encoding="utf-8").strip()


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "wow-forever-coach-mcp data export"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read(256 << 20)


def fetch(work: Path, release: str | None = None) -> Path:
    """The release zip in `work`, checked against the release's SHA256SUMS."""
    release = release or tag()
    name = f"Polestar-{release.lstrip('v')}.zip"
    sums = _get(URL.format(tag=release, name="SHA256SUMS")).decode("utf-8")
    want = next((ln.split()[0] for ln in sums.splitlines() if ln.split()[-1:] == [name]), None)
    if not want:
        raise SystemExit(f"{release}'s SHA256SUMS names no {name}")
    out = Path(work) / name
    if out.is_file() and hashlib.sha256(out.read_bytes()).hexdigest() == want:
        return out
    body = _get(URL.format(tag=release, name=name))
    if hashlib.sha256(body).hexdigest() != want:
        raise SystemExit(f"{name} doesn't match {release}'s SHA256SUMS: nothing written")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(body)
    return out


def parse(text: str, groups: tuple[str, ...] = GROUPS) -> dict[int, list[str]]:
    """id -> its record's fields, for `groups` (default: the item and recipe groups) of one Codex file."""
    out: dict[int, list[str]] = {}
    for m in REGISTER.finditer(text):
        if m.group(1) not in groups:
            continue
        for line in m.group(3).replace("\\n", "\n").replace("\\t", "\t").split("\n"):
            ident, _, rec = line.partition("\t")
            if ident.isdigit() and rec:
                out[int(ident)] = rec.split(";")
    return out


def records(zip_path: Path) -> dict[int, list[str]]:
    """Every item and recipe record of the zip's Codex files. A Codex file that is too big, isn't UTF-8 or
    holds no record stops the export, named: a format change upstream must not thin a table quietly."""
    out: dict[int, list[str]] = {}
    with zipfile.ZipFile(zip_path) as z:
        for info in sorted(z.infolist(), key=lambda i: i.filename):
            n = info.filename
            if not FILES.fullmatch(n):
                continue
            if info.file_size > MAX_MEMBER:
                raise SystemExit(f"{zip_path}: {n} is {info.file_size} bytes, over {MAX_MEMBER}")
            try:
                got = parse(z.read(n).decode("utf-8"))
            except UnicodeDecodeError as e:
                raise SystemExit(f"{zip_path}: {n} isn't UTF-8 ({e})") from e
            if not got:
                raise SystemExit(f"{zip_path}: {n} holds no Codex item or recipe record")
            out.update(got)
    if not out:
        raise SystemExit(f"{zip_path}: no Codex item records")
    return out


def names(text: str, groups: tuple[str, ...]) -> dict[int, str]:
    """id -> its English name, for `groups` of one Codex file (the names blob: id, flags, name)."""
    out: dict[int, str] = {}
    for m in NAMES.finditer(text):
        if m.group(1) not in groups:
            continue
        for line in m.group(2).replace("\\n", "\n").replace("\\t", "\t").split("\n"):
            f = line.split("\t")
            if len(f) == 3 and f[0].isdigit():
                out[int(f[0])] = f[2].replace('\\"', '"').replace("\\\\", "\\")
    return out


def member(zip_path: Path, pattern: str, groups: tuple[str, ...]) -> tuple[dict[int, list[str]], dict[int, str]]:
    """(records, names) of `groups` across the zip's Codex files matching `pattern` (a fullmatch on the
    member name). A file too big or not UTF-8, or no record at all, stops the export, named."""
    recs: dict[int, list[str]] = {}
    nm: dict[int, str] = {}
    with zipfile.ZipFile(zip_path) as z:
        for info in sorted(z.infolist(), key=lambda i: i.filename):
            if not re.fullmatch(pattern, info.filename):
                continue
            if info.file_size > MAX_MEMBER:
                raise SystemExit(f"{zip_path}: {info.filename} is {info.file_size} bytes, over {MAX_MEMBER}")
            try:
                text = z.read(info.filename).decode("utf-8")
            except UnicodeDecodeError as e:
                raise SystemExit(f"{zip_path}: {info.filename} isn't UTF-8 ({e})") from e
            recs.update(parse(text, groups))
            nm.update(names(text, groups))
    if not nm:
        raise SystemExit(f"{zip_path}: no Codex {'/'.join(groups)} entries in {pattern}")
    return recs, nm


def vendor(rec: list[str]) -> tuple[list[int], list[int]]:
    """(copper per vendor stack at vendors with unlimited stock, at vendors with limited stock)."""
    free, limited = [], []
    for s in rec[7:]:
        if not s.startswith("v"):
            continue
        f = s[1:].split(",")
        if len(f) > 1 and f[1].isdigit():
            (limited if len(f) > 2 and f[2] else free).append(int(f[1]))
    return free, limited


def skill(rec: list[str]) -> int | None:
    """The rank a recipe item asks (field 7), when it names one."""
    return int(rec[6]) if len(rec) > 6 and rec[6].isdigit() else None


if __name__ == "__main__":
    print(fetch(Path(sys.argv[1] if len(sys.argv) > 1 else ".")))

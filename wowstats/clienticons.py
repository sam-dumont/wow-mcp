"""The game's item and talent icons, from the person's own game client.

The pages draw every item and talent with the game's own icon. It comes
from the same place as the 3D view's files (wowstats.assets): the person's
shipper reads it from their own WoW install (Interface/Icons/*.blp, found by
the FileDataID that ManifestInterfaceData gives the icon's name) and sends it
to their own server, which turns it into a PNG here and keeps that next to
the file. Nothing is fetched from any other site, and one person's icons
never serve another's pages.

What the shipper is asked for (`wanted`): the icon of every item the item
catalog knows (3,586 distinct icons in 1.60.1), every talent's (366) and the
question mark, 3,813 BLP files, 20.6 MB with their mipmaps (measured on the
1.60.1.71139 client, 2026-12-07). Until one has arrived the page draws its
own mark for it (web/items.js), never an empty frame.

The BLP reader is our own, standard library only: BLP2 with DXT1, DXT3,
DXT5, raw BGRA or a palette (every encoding Forever's icons use: 1,424
DXT3, 1,429 DXT1, 643 DXT5, 2 raw in 1.60.1). Alpha is laid over black, as
the demo's icons (tools/fixtures/demo_icons.py) and the game's frames have
it; sizes as the page asks for them (large 56 px, medium 36 px).

The Blizzard Legal FAQ ("Can I use Blizzard Entertainment's images, text or
sound on my web page?" "Yes, within certain limits.") grants a home,
noncommercial, personal-use license with the notices kept; icons read from
each player's own client for their own site fit it. The repository and the
images carry none.
"""

from __future__ import annotations

import contextlib
import struct
import threading
import zlib
from pathlib import Path

SIZES = {"large": 56, "medium": 36}
MAX_SIDE = 512  # an icon is 64 px; a few are 128 or 256


class BadBlp(ValueError):
    pass


# ------------------------------------------------------------------ BLP


def _rgb565(c: int) -> tuple[int, int, int]:
    r, g, b = (c >> 11) & 31, (c >> 5) & 63, c & 31
    return (r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)


def _colors(block: bytes, dxt1: bool) -> list[tuple[int, int, int, int]]:
    c0, c1 = struct.unpack_from("<HH", block)
    a, b = _rgb565(c0), _rgb565(c1)
    if c0 > c1 or not dxt1:
        return [(*a, 255), (*b, 255), (*((2 * x + y) // 3 for x, y in zip(a, b, strict=True)), 255),
                (*((x + 2 * y) // 3 for x, y in zip(a, b, strict=True)), 255)]
    return [(*a, 255), (*b, 255), (*((x + y) // 2 for x, y in zip(a, b, strict=True)), 255), (0, 0, 0, 0)]


def _dxt(data: bytes, w: int, h: int, kind: str) -> bytearray:
    out = bytearray(w * h * 4)
    step = 8 if kind == "dxt1" else 16
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    if len(data) < bw * bh * step:
        raise BadBlp("truncated DXT data")
    pos = 0
    for by in range(bh):
        for bx in range(bw):
            blk = data[pos:pos + step]
            pos += step
            alpha = None
            if kind == "dxt3":
                bits = int.from_bytes(blk[:8], "little")
                alpha = [((bits >> (4 * i)) & 15) * 17 for i in range(16)]
            elif kind == "dxt5":
                a0, a1 = blk[0], blk[1]
                if a0 > a1:
                    pal = [a0, a1] + [((7 - i) * a0 + i * a1) // 7 for i in range(1, 7)]
                else:
                    pal = [a0, a1] + [((5 - i) * a0 + i * a1) // 5 for i in range(1, 5)] + [0, 255]
                bits = int.from_bytes(blk[2:8], "little")
                alpha = [pal[(bits >> (3 * i)) & 7] for i in range(16)]
            cb = blk[step - 8:]
            cols = _colors(cb, kind == "dxt1")
            idx = int.from_bytes(cb[4:8], "little")
            for i in range(16):
                x, y = bx * 4 + (i & 3), by * 4 + (i >> 2)
                if x >= w or y >= h:
                    continue
                r, g, b, a = cols[(idx >> (2 * i)) & 3]
                o = (y * w + x) * 4
                out[o:o + 4] = bytes((r, g, b, a if alpha is None else alpha[i]))
    return out


def rgba(blp: bytes) -> tuple[int, int, bytearray]:
    """The first mipmap of a BLP2 as (width, height, RGBA bytes)."""
    if len(blp) < 148 + 1024 or blp[:4] != b"BLP2":
        raise BadBlp("not a BLP2 file")
    encoding, depth, atype = blp[8], blp[9], blp[10]
    w, h = struct.unpack_from("<II", blp, 12)
    off, size = struct.unpack_from("<I", blp, 20)[0], struct.unpack_from("<I", blp, 84)[0]
    if not (0 < w <= MAX_SIDE and 0 < h <= MAX_SIDE) or off + size > len(blp) or size == 0:
        raise BadBlp("bad BLP header")
    data = blp[off:off + size]
    if encoding == 2:
        kind = "dxt1" if depth <= 1 else "dxt5" if atype == 7 else "dxt3"
        return w, h, _dxt(data, w, h, kind)
    if encoding == 3:
        if len(data) < w * h * 4:
            raise BadBlp("truncated BGRA data")
        out = bytearray(data[:w * h * 4])
        out[0::4], out[2::4] = out[2::4], out[0::4]
        return w, h, out
    if encoding == 1:
        pal = blp[148:148 + 1024]
        n = w * h
        if len(data) < n:
            raise BadBlp("truncated palette data")
        out = bytearray(n * 4)
        for i in range(n):
            p = data[i] * 4
            out[i * 4:i * 4 + 4] = bytes((pal[p + 2], pal[p + 1], pal[p], 255))
        if depth == 8 and len(data) >= 2 * n:
            out[3::4] = data[n:2 * n]
        elif depth == 1 and len(data) >= n + (n + 7) // 8:
            out[3::4] = bytes(255 if data[n + i // 8] >> (i % 8) & 1 else 0 for i in range(n))
        elif depth == 4 and len(data) >= n + (n + 1) // 2:
            out[3::4] = bytes(((data[n + i // 2] >> (4 * (i & 1))) & 15) * 17 for i in range(n))
        return w, h, out
    raise BadBlp(f"BLP encoding {encoding} isn't read here")


# ------------------------------------------------------------------ PNG


def _over_black(w: int, h: int, px: bytearray) -> list[list[float]]:
    """RGB rows, alpha laid over black."""
    rows = []
    for y in range(h):
        row = []
        for x in range(w):
            o = (y * w + x) * 4
            a = px[o + 3] / 255
            row.extend((px[o] * a, px[o + 1] * a, px[o + 2] * a))
        rows.append(row)
    return rows


def _resize(rows: list[list[float]], w: int, h: int, side: int) -> list[bytes]:
    """Area average to side x side (the icons are square)."""
    def spans(n):
        out = []
        for i in range(side):
            a, b = i * n / side, (i + 1) * n / side
            out.append([(j, min(b, j + 1) - max(a, j)) for j in range(int(a), min(n, int(-(-b // 1))))
                        if min(b, j + 1) - max(a, j) > 0])
        return out

    xs, ys = spans(w), spans(h)
    sx, sy = w / side, h / side
    out = []
    for yspan in ys:
        line = bytearray()
        for xspan in xs:
            acc = [0.0, 0.0, 0.0]
            for y, wy in yspan:
                r = rows[y]
                for x, wx in xspan:
                    f = wy * wx
                    acc[0] += r[3 * x] * f
                    acc[1] += r[3 * x + 1] * f
                    acc[2] += r[3 * x + 2] * f
            line.extend(min(255, round(c / (sx * sy))) for c in acc)
        out.append(bytes(line))
    return out


def png(rows: list[bytes], w: int, h: int) -> bytes:
    """An 8-bit RGB PNG of these rows (filter: Sub)."""
    raw = bytearray()
    for r in rows:
        raw.append(1)
        raw.extend(r[:3])
        raw.extend((r[i] - r[i - 3]) & 255 for i in range(3, len(r)))

    def chunk(t: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def pngs(blp: bytes) -> dict[str, bytes]:
    """A BLP icon as one PNG per page size."""
    w, h, px = rgba(blp)
    rows = _over_black(w, h, px)
    return {size: png(_resize(rows, w, h, side), side, side) for size, side in SIZES.items()}


# ------------------------------------------------------------------ the person's icons


class Icons:
    """One person's icons: PNGs made from the BLPs their shipper sent, kept
    under <cache>/icons/<size>/<name>.png (the Store's own folder; for the
    publisher's RemoteStore, its cache). `files()` gives the icon name ->
    FileDataID map (name_to_file)."""

    def __init__(self, store, cache: Path | None, files=None):
        self.store = store
        self.cache = cache
        self.files = files or name_to_file
        self.lock = threading.Lock()
        self._memo: dict[tuple[str, str], bytes] = {}
        self.missed: set[int] = set()  # asked for, not sent yet: the shipper's next run brings them

    def get(self, name: str, size: str) -> bytes | None:
        """The icon's PNG, or None while the shipper hasn't sent it (or the
        client has no such icon)."""
        from wowstats.upstream import ICON_NAME, write_file

        if size not in SIZES or not isinstance(name, str) or not ICON_NAME.fullmatch(name):
            return None
        with self.lock:
            if (name, size) in self._memo:
                return self._memo[(name, size)]
        path = self.cache / "icons" / size / f"{name}.png" if self.cache is not None else None
        if path is not None:
            with contextlib.suppress(OSError):
                body = path.read_bytes()
                if body.startswith(PNG):
                    return body
        fdid = self.files().get(name)
        if not fdid or self.store is None:
            return None
        blp = self.store.read(fdid)
        if not blp:
            with self.lock:
                self.missed.add(fdid)
            return None
        try:
            made = pngs(blp)
        except BadBlp:
            return None
        if path is not None:
            for s, body in made.items():
                with contextlib.suppress(OSError):
                    write_file(self.cache / "icons" / s / f"{name}.png", body)
        else:
            with self.lock:
                self._memo.update({(name, s): b for s, b in made.items()})
        return made[size]

    def wanted(self) -> set[int]:
        """What the shipper should send: every icon a page can draw, and any
        other a page asked for (an item only the person's own client knows)."""
        with self.lock:
            missed = set(self.missed)
        return wanted_files() | missed


def folder(store) -> Path | None:
    """Where a store's PNGs go: a Store's own folder; beside a RemoteStore's
    cache, never in it (it clears every folder there but its build's)."""
    root = getattr(store, "root", None)
    if root is not None:
        return Path(root)
    cache = getattr(store, "cache", None)
    return Path(cache).with_name(Path(cache).name + "-icons") if cache is not None else None


PNG = b"\x89PNG\r\n\x1a\n"


def image_type(body: bytes) -> str:
    """The icon's media type by its first bytes (the hosted demo's are JPEGs)."""
    return "image/png" if body.startswith(PNG) else "image/jpeg"


def wanted_names() -> set[str]:
    """Every icon a page can draw: each catalog item's, each talent's (the
    class reference, read from the client's tables), and the question mark."""
    from wowstats import classguide, itemcard

    cat = itemcard.shared()
    cat.many(())  # loads the catalog
    names = {c.get("i") for c in cat.cards.values() if isinstance(c, dict)}
    ref = classguide._load("ref", "class-reference.json").get("classes") or {}
    names |= {t.get("icon") for c in ref.values() if isinstance(c, dict)
              for t in (c.get("talents") or {}).values() if isinstance(t, dict)}
    return {n for n in names if isinstance(n, str)} | {itemcard.QUESTION}


_files: dict = {}
_files_lock = threading.Lock()


def _catalog_key():
    from wowstats import itemcard

    cat = itemcard.shared()
    cat.many(())
    return cat, (cat.build, len(cat.cards), len(cat.icon_files))


def name_to_file() -> dict[str, int]:
    """icon name -> its FileDataID (the lowest when two share a name), from
    the item catalog's ManifestInterfaceData."""
    cat, key = _catalog_key()
    with _files_lock:
        if _files.get("by_name", (None,))[0] != key:
            out: dict[str, int] = {}
            for fdid in sorted(cat.icon_files):
                out.setdefault(cat.icon_files[fdid], fdid)
            _files["by_name"] = (key, out)
        return _files["by_name"][1]


def wanted_files() -> set[int]:
    """The FileDataIDs of wanted_names(), worked out once per catalog."""
    _, key = _catalog_key()
    with _files_lock:
        hit = _files.get("wanted")
        if hit and hit[0] == key:
            return set(hit[1])
    by = name_to_file()
    out = frozenset(by[n] for n in wanted_names() if n in by)
    with _files_lock:
        _files["wanted"] = (key, out)
    return set(out)

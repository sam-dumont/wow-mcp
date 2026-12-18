"""The item and talent icons from the person's own game client
(wow_forever_coach.clienticons): the BLP reader, the PNGs, what the shipper is asked
for, and that no page or server path reaches an outside image host."""

import re
import struct
import zlib
from pathlib import Path

import pytest

from wow_forever_coach import assets, clienticons, itemcard

ROOT = Path(__file__).resolve().parents[1]


def _blp(encoding: int, depth: int, atype: int, w: int, h: int, data: bytes, palette: bytes = b"") -> bytes:
    head = b"BLP2" + struct.pack("<I", 1) + bytes((encoding, depth, atype, 0)) + struct.pack("<II", w, h)
    offsets = struct.pack("<16I", 148 + 1024, *([0] * 15))
    sizes = struct.pack("<16I", len(data), *([0] * 15))
    return head + offsets + sizes + palette.ljust(1024, b"\0") + data


def blp_raw(w: int, h: int, rgba: tuple[int, int, int, int]) -> bytes:
    """A BLP2 of one colour, raw BGRA (encoding 3)."""
    r, g, b, a = rgba
    return _blp(3, 8, 8, w, h, bytes((b, g, r, a)) * (w * h))


def png_pixels(body: bytes) -> tuple[int, int, list[bytes]]:
    """(width, height, RGB rows) of the PNGs clienticons writes (8-bit RGB, Sub filter)."""
    assert body.startswith(clienticons.PNG)
    w, h, depth, ctype = struct.unpack(">IIBB", body[16:26])
    assert (depth, ctype) == (8, 2)
    pos, idat = 8, b""
    while pos < len(body):
        n = struct.unpack(">I", body[pos:pos + 4])[0]
        kind, chunk = body[pos + 4:pos + 8], body[pos + 8:pos + 8 + n]
        assert zlib.crc32(kind + chunk) == struct.unpack(">I", body[pos + 8 + n:pos + 12 + n])[0]
        idat += chunk if kind == b"IDAT" else b""
        pos += 12 + n
    raw, rows, stride = zlib.decompress(idat), [], w * 3 + 1
    for y in range(h):
        line = raw[y * stride:(y + 1) * stride]
        assert line[0] == 1
        row = bytearray(line[1:])
        for i in range(3, len(row)):
            row[i] = (row[i] + row[i - 3]) & 255
        rows.append(bytes(row))
    return w, h, rows


def test_raw_bgra_becomes_png_of_both_sizes_with_alpha_over_black():
    made = clienticons.pngs(blp_raw(64, 64, (200, 100, 50, 255)))
    assert set(made) == {"large", "medium"}
    w, h, rows = png_pixels(made["large"])
    assert (w, h) == (56, 56) and rows[0][:3] == bytes((200, 100, 50)) and rows[-1][-3:] == bytes((200, 100, 50))
    assert png_pixels(made["medium"])[:2] == (36, 36)
    _, _, half = png_pixels(clienticons.pngs(blp_raw(64, 64, (200, 100, 50, 128)))["medium"])
    assert half[5][:3] == bytes((100, 50, 25)), "half alpha over black"


def test_dxt1_dxt3_dxt5_and_palette_decode():
    # One 4x4 block: colour 0 pure red (0xF800), colour 1 pure blue (0x001F), every index 0, then 1.
    red_then_blue = struct.pack("<HHI", 0xF800, 0x001F, 0x55555555)  # every pixel index 1: blue
    w, h, px = clienticons.rgba(_blp(2, 0, 0, 4, 4, red_then_blue))
    assert (w, h) == (4, 4) and px[:4] == bytes((0, 0, 255, 255))
    dxt3 = b"\x11" * 8 + struct.pack("<HHI", 0xF800, 0x001F, 0)  # alpha 1/15 everywhere, red
    assert clienticons.rgba(_blp(2, 8, 1, 4, 4, dxt3))[2][:4] == bytes((255, 0, 0, 17))
    dxt5 = bytes((200, 10)) + b"\0" * 6 + struct.pack("<HHI", 0x07E0, 0, 0)  # alpha index 0 = 200, green
    assert clienticons.rgba(_blp(2, 8, 7, 4, 4, dxt5))[2][:4] == bytes((0, 255, 0, 200))
    pal = bytes((10, 20, 30, 0)) + bytes((1, 2, 3, 0))  # BGRA: entry 0 is RGB (30, 20, 10)
    px = clienticons.rgba(_blp(1, 8, 0, 2, 1, bytes((0, 1)) + bytes((255, 7)), pal))[2]
    assert px == bytearray((30, 20, 10, 255, 3, 2, 1, 7))


@pytest.mark.parametrize("bad", [b"", b"BLP1" + b"\0" * 2000, _blp(2, 0, 0, 64, 64, b"\0" * 8),
                                 _blp(9, 0, 0, 4, 4, b"\0" * 64), _blp(3, 8, 8, 4096, 4096, b"\0" * 64)])
def test_a_bad_blp_is_refused_not_crashed_on(bad):
    with pytest.raises(clienticons.BadBlp):
        clienticons.rgba(bad)


class Cat:
    build = "1.60.1.71139"
    icon_files = {135349: "inv_sword_39", 135350: "inv_sword_39", 134400: "inv_misc_questionmark",
                  136000: "spell_holy_wordfortitude", 999: "unused_icon"}
    cards = {19019: {"i": "inv_sword_39"}, 2589: {}}

    def many(self, ids):
        return {}


def test_the_shipper_is_asked_for_every_catalog_and_talent_icon(tmp_path, monkeypatch):
    from wow_forever_coach import classguide

    monkeypatch.setattr(itemcard, "shared", lambda: Cat())
    monkeypatch.setattr(classguide, "_load", lambda key, name: {"classes": {
        "PRIEST": {"talents": {"1": {"icon": "spell_holy_wordfortitude"}}}}})
    assert clienticons.wanted_names() == {"inv_sword_39", "spell_holy_wordfortitude", "inv_misc_questionmark"}
    assert clienticons.wanted_files() == {135349, 136000, 134400}, "the lowest file id of a shared name"
    a = assets.Assets({"MODEL3D_ASSETS_DIR": str(tmp_path)}, None)
    icons = clienticons.Icons(a.store, tmp_path)
    a.icons_wanted = icons.wanted
    assert set(a.need("1.60.1.71139")["files"]) == {135349, 136000, 134400}
    assert a.accepts(135349) and not a.accepts(999)
    a.store.put_file(135349, blp_raw(64, 64, (1, 2, 3, 255)))
    assert 135349 not in a.need("1.60.1.71139")["files"]
    body = icons.get("inv_sword_39", "large")
    assert body.startswith(clienticons.PNG) and (tmp_path / "icons" / "medium" / "inv_sword_39.png").is_file()
    assert icons.get("inv_sword_39", "large") == body
    # An icon a page asked for that no catalog item carries (an item only the
    # person's own client knows) is asked for too.
    assert icons.get("unused_icon", "medium") is None and a.accepts(999)
    for bad in ("../x", "INV_UPPER", "", "inv_sword_39.png"):
        assert icons.get(bad, "large") is None
    assert icons.get("inv_sword_39", "huge") is None


def test_the_store_counts_its_size_once_not_per_upload(tmp_path, monkeypatch):
    store = assets.Store(tmp_path, 1)
    walks = []
    real = Path.rglob
    monkeypatch.setattr(Path, "rglob", lambda self, pat: walks.append(pat) or real(self, pat))
    for i in range(1, 30):
        store.put_file(i, blp_raw(8, 8, (i, i, i, 255)))
    assert len(walks) == 1 and store.used() == sum(p.stat().st_size for p in tmp_path.rglob("*") if p.is_file())
    with pytest.raises(assets.Refused):
        store.put_file(99, b"BLP2" + b"\0" * (1024 * 1024))


# The pages and the server: no outside image host. Wowhead stays a link
# target (an item's page), never a source the browser or the server loads.
SOURCES = [p for d in ("web", "wow_forever_coach", "site/src", "site/scripts") for p in (ROOT / d).rglob("*")
           if p.is_file() and p.suffix in (".js", ".mjs", ".html", ".css", ".py", ".astro", ".ts", ".md")]
LOADS = re.compile(r"""(?:src\s*=|url\(|fetch\(|srcset\s*=|<img|Image\(\)|urlopen)\s*[^;\n]{0,200}?"""
                   r"""(?:wowhead\.com|zamimg\.com|wow\.zamimg)""", re.I)


def test_no_page_or_server_path_loads_from_wowhead_or_zamimg():
    assert SOURCES, "the source folders moved"
    hits = []
    for p in SOURCES:
        text = p.read_text(encoding="utf-8", errors="replace")
        if "zamimg" in text.lower():
            hits.append(f"{p.relative_to(ROOT)}: zamimg")
        hits += [f"{p.relative_to(ROOT)}: {m.group(0)[:80]}" for m in LOADS.finditer(text)]
    assert not hits, hits
    from wow_forever_coach import upstream

    assert not upstream.allowed("https://wow.zamimg.com/images/wow/icons/large/inv_sword_39.jpg")
    assert not upstream.allowed("https://www.wowhead.com/forever/item=19019")


def test_the_publishers_pngs_stay_out_of_its_remote_table_cache(tmp_path):
    remote = assets.RemoteStore("http://full.invalid/share/", {}, tmp_path)
    where = clienticons.folder(remote)
    assert where.parent == remote.cache.parent and where != remote.cache
    assert clienticons.folder(assets.Store(tmp_path / "own")) == tmp_path / "own"

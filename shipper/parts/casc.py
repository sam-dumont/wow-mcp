from __future__ import annotations

import bisect
import hashlib
import json
import re
import struct
import sys
import time
import zlib
from pathlib import Path

# ---------------------------------------------------------------------------
# The 3D view's files, read from this computer's own WoW install (CASC)
# ---------------------------------------------------------------------------
#
# The 3D view draws each character from the game's own files: its models
# (.m2, .skin, .skel, .anim), textures (.blp) and a few client tables (.db2).
# They come from the player's own installed client, read here, and go only to
# the player's own server (docs/model3d.md): nothing comes from a third-party
# site. Read-only: nothing in the WoW folder is ever written, and only the
# files the server asks for are read (plus what those models name: their
# first skin, their textures, their skeleton and its parent, and the
# animations the 3D view plays, CASC_ANIMATIONS; never the other 1,500
# animations of a character model).
#
# The storage format is CASC. This reader follows wow.export's
# (github.com/Kruithne/wow.export, MIT: casc/casc-source-local.js,
# casc-source.js, blte-reader.js): .build.info names the build, its config
# names the encoding and root files, the local indexes (Data/data/*.idx) say
# where each file sits in the data.NNN archives, and every file is BLTE
# (raw or zlib blocks). Encrypted files and files the install hasn't
# downloaded are reported missing: nothing is fetched from Blizzard's CDN.
# Each file's content key is its MD5, checked before it is used.

CASC_PRODUCT = "wowf"  # WoW Forever in .build.info
CASC_LOCALES = {"enUS": 0x2, "koKR": 0x4, "frFR": 0x10, "deDE": 0x20, "zhCN": 0x40, "esES": 0x80,
                "zhTW": 0x100, "enGB": 0x200, "esMX": 0x1000, "ruRU": 0x2000, "ptBR": 0x4000,
                "itIT": 0x8000, "ptPT": 0x10000}
CASC_LOW_VIOLENCE = 0x80
CASC_NO_NAME_HASH = 0x10000000
CASC_WINDOWS, CASC_MACOS, CASC_DO_NOT_LOAD = 0x8, 0x10, 0x100
CASC_ROOT_MAGIC = 0x4D465354  # "TSFM"
CASC_MAX_FILE = 64 * 1024 * 1024  # no model, texture or table of one character is near this
# The storage's own tables (encoding, root) are far larger: a full client's
# encoding table passed 64 MB on the owner's first proof run (2026-11-20).
CASC_MAX_SYSTEM = 1024 * 1024 * 1024
# The AnimationData ids the 3D view plays: Stand (0), HandsClosed (15, on a
# hand that holds a weapon) and the moves it plays now and then (attack,
# cast, channel, roar, emotes), plus the seated rider (91) and its mount's
# walk (4) and run (5). The server's list (wow_forever_coach.assets.ANIMATIONS,
# from web/model3d/m3d/draw.js); a test keeps them equal.
CASC_ANIMATIONS = frozenset({0, 4, 5, 9, 10, 14, 15, 16, 17, 18, 19, 25, 26, 27, 28, 29, 46, 48, 49, 51, 52, 53, 54, 55,
                        60, 64, 65, 66, 68, 70, 91, 95, 105, 106, 107, 108, 109, 110, 111, 112, 124, 125, 159})
# What a file is, by its first four bytes.
CASC_KINDS = {b"MD21": "m2", b"SKIN": "skin", b"SKL1": "skel", b"AFM2": "anim", b"AFSA": "anim",
              b"AFSB": "anim", b"BLP2": "blp", b"WDC3": "db2", b"WDC4": "db2", b"WDC5": "db2"}


class CascError(Exception):
    """The install can't be read at all (no build info, no config)."""


class CascMissing(Exception):
    """One file can't be had from this install (not stored, encrypted)."""


def _rot32(x: int, k: int) -> int:
    return ((x << k) | (x >> (32 - k))) & 0xFFFFFFFF


def jenkins96(path: str) -> int:
    """The root's name hash of a game path: Bob Jenkins' lookup3 hashlittle2
    of the path in capitals with backslashes, as (c << 32) | b."""
    c, b = hashlittle2(path.upper().replace("/", "\\").encode())
    return (c << 32) | b


def hashlittle2(k: bytes) -> tuple[int, int]:
    """lookup3's hashlittle2 with both seeds 0: (c, b)."""
    m = 0xFFFFFFFF
    n = len(k)
    a = b = c = (0xDEADBEEF + n) & m
    o = 0
    while n > 12:
        a = (a + int.from_bytes(k[o:o + 4], "little")) & m
        b = (b + int.from_bytes(k[o + 4:o + 8], "little")) & m
        c = (c + int.from_bytes(k[o + 8:o + 12], "little")) & m
        a = (a - c) & m; a ^= _rot32(c, 4); c = (c + b) & m  # noqa: E702 - lookup3's mix, line for line
        b = (b - a) & m; b ^= _rot32(a, 6); a = (a + c) & m  # noqa: E702
        c = (c - b) & m; c ^= _rot32(b, 8); b = (b + a) & m  # noqa: E702
        a = (a - c) & m; a ^= _rot32(c, 16); c = (c + b) & m  # noqa: E702
        b = (b - a) & m; b ^= _rot32(a, 19); a = (a + c) & m  # noqa: E702
        c = (c - b) & m; c ^= _rot32(b, 4); b = (b + a) & m  # noqa: E702
        n -= 12
        o += 12
    if n == 0:
        return c, b
    tail = k[o:o + n] + bytes(12 - n)
    a = (a + int.from_bytes(tail[0:4], "little")) & m
    b = (b + int.from_bytes(tail[4:8], "little")) & m
    c = (c + int.from_bytes(tail[8:12], "little")) & m
    c ^= b; c = (c - _rot32(b, 14)) & m  # noqa: E702 - lookup3's final, line for line
    a ^= c; a = (a - _rot32(c, 11)) & m  # noqa: E702
    b ^= a; b = (b - _rot32(a, 25)) & m  # noqa: E702
    c ^= b; c = (c - _rot32(b, 16)) & m  # noqa: E702
    a ^= c; a = (a - _rot32(c, 4)) & m  # noqa: E702
    b ^= a; b = (b - _rot32(a, 14)) & m  # noqa: E702
    c ^= b; c = (c - _rot32(b, 24)) & m  # noqa: E702
    return c, b


def db2_path(table: str) -> str:
    return f"DBFilesClient/{table}.db2"


class Blte:
    """One BLTE-encoded file, its blocks decoded as they are read."""

    def __init__(self, data: bytes, blank_encrypted: bool = False, limit: int = CASC_MAX_SYSTEM, depth: int = 0):
        # Client tables keep their hidden rows in encrypted blocks inside an
        # otherwise plain file (no key here): with `blank_encrypted` those
        # blocks read as zeros, as wow.export does, and the table reader
        # skips their sections. `blanked` says it happened.
        # `limit`: the most the whole file may decode to, checked against the
        # declared sizes before anything is inflated, and each block held to
        # its own declared size (client review 2026-11-20, L3: 81 KB on disk
        # declared 16 bytes and decoded to 80 MB). `depth`: a block that is
        # itself BLTE (mode F) nests once or twice at most.
        self.blank_encrypted, self.blanked, self.limit, self.depth = blank_encrypted, False, limit, depth
        if depth > 2:
            raise CascMissing("BLTE nested too deep")
        if data[:4] != b"BLTE":
            raise CascMissing("not a BLTE file")
        header = struct.unpack_from(">I", data, 4)[0]
        self.data = data
        self.blocks: list[tuple[int, int, int, bytes]] = []  # (raw offset, raw size, decoded size, md5)
        if header == 0:
            self.blocks.append((8, len(data) - 8, -1, b""))
        else:
            if data[8] != 0x0F:
                raise CascMissing("unknown BLTE table")
            n = int.from_bytes(data[9:12], "big")
            if not n or header != 12 + 24 * n:
                raise CascMissing("bad BLTE header")
            pos = header
            for i in range(n):
                comp, dec = struct.unpack_from(">II", data, 12 + 24 * i)
                self.blocks.append((pos, comp, dec, data[20 + 24 * i:36 + 24 * i]))
                pos += comp
            if pos > len(data):
                raise CascMissing("BLTE file cut short")
        self.cache: dict[int, bytes] = {}
        self.starts: list[int] = []
        at = 0
        for _, _, dec, _ in self.blocks:
            self.starts.append(at)
            at += max(dec, 0)
        self.size = at if all(b[2] >= 0 for b in self.blocks) else -1
        if self.size > limit:
            raise CascMissing("too large")

    def block(self, i: int) -> bytes:
        if i not in self.cache:
            off, comp, dec, md5 = self.blocks[i]
            raw = self.data[off:off + comp]
            if md5 and md5 != bytes(16) and hashlib.md5(raw).digest() != md5:
                raise CascMissing("a BLTE block doesn't match its checksum")
            if raw[:1] == b"E" and self.blank_encrypted and dec >= 0:
                self.blanked = True
                self.cache[i] = bytes(dec)
            else:
                self.cache[i] = _blte_block(raw, dec, self.limit, self.depth)
        return self.cache[i]

    def md5(self) -> bytes:
        """The decoded file's MD5 (its content key), block by block, none
        of them kept: the encoding table is 140 MB decoded."""
        h = hashlib.md5()
        if self.size < 0:
            h.update(self.block(0))
            return h.digest()
        for i in range(len(self.blocks)):
            had = i in self.cache
            h.update(self.block(i))
            if not had:
                del self.cache[i]
        return h.digest()

    def read(self, start: int = 0, length: int | None = None) -> bytes:
        """Decoded bytes [start, start + length), only the blocks they touch."""
        if self.size < 0:  # one block of unknown size: decode it whole
            whole = self.block(0)
            return whole[start:] if length is None else whole[start:start + length]
        end = self.size if length is None else min(self.size, start + length)
        out = []
        for i, s in enumerate(self.starts):
            e = s + self.blocks[i][2]
            if e <= start or s >= end:
                continue
            b = self.block(i)
            out.append(b[max(start - s, 0):end - s])
        return b"".join(out)


def _blte_block(raw: bytes, dec: int = -1, limit: int = CASC_MAX_SYSTEM, depth: int = 0) -> bytes:
    """One block, decoded to at most its declared size `dec` (-1: unknown,
    then `limit`); a block that decodes to more, or less, is refused."""
    cap = dec if 0 <= dec <= limit else limit
    mode = raw[:1]
    if mode == b"N":
        out = raw[1:]
    elif mode == b"Z":
        d = zlib.decompressobj()
        out = d.decompress(raw[1:], cap + 1)
        if len(out) > cap or d.unconsumed_tail:
            raise CascMissing("a BLTE block is too large")
    elif mode == b"F":
        out = Blte(raw[1:], limit=cap, depth=depth + 1).read()
    elif mode == b"E":
        raise CascMissing("encrypted")
    else:
        raise CascMissing(f"BLTE mode {mode!r} isn't supported")
    if dec >= 0 and len(out) != dec:
        raise CascMissing("a BLTE block isn't its declared size")
    return out


def _config(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


class Casc:
    """The game's storage in one WoW install, read-only. `root` is the folder
    holding `.build.info` (the one above `_forever_`)."""

    def __init__(self, root: Path, product: str = CASC_PRODUCT):
        self.root = Path(root)
        self.data_dir = self.root / "Data"
        try:
            info = (self.root / ".build.info").read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise CascError(f"no .build.info in {self.root} ({e.strerror or e})") from None
        lines = [ln for ln in info.splitlines() if ln.strip()]
        if not lines:
            raise CascError(".build.info is empty")
        cols = [h.split("!")[0] for h in lines[0].split("|")]
        rows = [dict(zip(cols, ln.split("|"), strict=False)) for ln in lines[1:]]
        rows = [r for r in rows if r.get("Product") == product]
        if not rows:
            raise CascError(f"this install has no {product} build")
        row = next((r for r in rows if r.get("Active") == "1"), rows[0])
        self.product = product
        self.build_key = (row.get("Build Key") or "").strip().lower()
        self.version = (row.get("Version") or "").strip()
        m = re.search(r"\b([a-z]{2}[A-Z]{2}) text\?", row.get("Tags") or "")
        self.locale_name = m.group(1) if m and m.group(1) in CASC_LOCALES else "enUS"
        self.locale = CASC_LOCALES[self.locale_name]
        if not re.fullmatch(r"[0-9a-f]{32}", self.build_key):
            raise CascError("no build key in .build.info")
        self.config = _config(self._config_file(self.build_key))
        self.blanked: set[bytes] = set()
        self._idx: dict[int, bytes] | None = None
        self._idx_seen: tuple = ()
        self._enc: tuple | None = None
        self._root: bytes | None = None
        # file id -> every root entry for it: (locale flags, content flags,
        # content key), in the root's order (content_keys fills it).
        self.variants: dict[int, list[tuple[int, int, bytes]]] = {}

    # -- files on disk

    def _config_file(self, key: str) -> str:
        p = self.data_dir / "config" / key[:2] / key[2:4] / key
        try:
            return p.read_text(encoding="utf-8", errors="replace")
        except OSError as e:
            raise CascError(f"no build config {key} ({e.strerror or e})") from None

    def _index_files(self) -> dict[int, list[tuple[int, Path]]]:
        """bucket -> its .idx files, newest version first."""
        out: dict[int, list[tuple[int, Path]]] = {}
        try:
            names = list((self.data_dir / "data").glob("*.idx"))
        except OSError:
            names = []
        for p in names:
            m = re.fullmatch(r"([0-9a-fA-F]{2})([0-9a-fA-F]{8})\.idx", p.name)
            if m:
                out.setdefault(int(m.group(1), 16), []).append((int(m.group(2), 16), p))
        for v in out.values():
            v.sort(reverse=True)
        return out

    @staticmethod
    def _index_header(raw: bytes) -> dict:
        """One .idx's header: after (header size, hash), version u16,
        bucket u8, extra u8, then the byte counts of an entry's size,
        position and key, the bits of the position that are the offset (the
        rest is the archive number), the segment size u64; the entries
        start at the next 16-byte boundary after (length u32, hash u32)."""
        hsize = struct.unpack_from("<I", raw, 0)[0]
        ver, bucket, extra, slen, olen, klen, bits, seg = struct.unpack_from("<HBBBBBBQ", raw, 8)
        at = (8 + hsize + 0x0F) & ~0x0F
        n = struct.unpack_from("<I", raw, at)[0]
        return {"header_size": hsize, "version": ver, "bucket": bucket, "extra": extra, "size_len": slen,
                "pos_len": olen, "key_len": klen, "offset_bits": bits, "segment": seg, "start": at + 8,
                "length": n}

    @classmethod
    def _index_entries(cls, raw: bytes) -> tuple[bytes, tuple[int, int, int, int]]:
        """(the entries, (key bytes, position bytes, size bytes, offset
        bits)): 9, 5, 4 and 30 in every client seen so far."""
        h = cls._index_header(raw)
        shape = (h["key_len"], h["pos_len"], h["size_len"], h["offset_bits"])
        if not (1 <= shape[0] <= 16 and 1 <= shape[1] <= 8 and 1 <= shape[2] <= 8 and 1 <= shape[3] < 8 * shape[1]):
            shape = (9, 5, 4, 30)
        esz = shape[0] + shape[1] + shape[2]
        n = h["length"]
        return raw[h["start"]:h["start"] + n - n % esz], shape

    def _indexes(self) -> dict[int, list[tuple[bytes, tuple[int, int, int, int]]]]:
        """bucket -> the entries of each of its .idx, newest first: an
        entry the newest one lacks is looked up in the older ones."""
        if self._idx is None:
            self._idx = {}
            self._idx_seen = self._index_stamp()
            for bucket, files in self._index_files().items():
                self._idx[bucket] = [self._index_entries(p.read_bytes()) for _, p in files]
            if not self._idx:
                raise CascError("no local indexes in Data/data")
        return self._idx

    def _index_stamp(self) -> tuple:
        out = []
        for files in self._index_files().values():
            for _, p in files:
                try:
                    st = p.stat()
                except OSError:
                    continue
                out.append((p.name, st.st_size, st.st_mtime_ns))
        return tuple(sorted(out))

    def _reindex(self) -> bool:
        """Read the indexes again if the launcher or the game rewrote them
        since they were read (the game writes the files it downloads while
        it runs): True when they changed."""
        if self._idx is None or self._index_stamp() == self._idx_seen:
            return False
        self._idx = None
        return True

    @staticmethod
    def _bucket(key9: bytes) -> int:
        x = 0
        for byte in key9:
            x ^= byte
        return (x & 0x0F) ^ (x >> 4)

    def _locations(self, ekey: bytes) -> list[tuple[int, int, int]]:
        """Every (archive, offset, size) the local indexes give an encoding
        key, the likeliest first: its bucket's newest .idx, the older ones,
        then the other buckets. A key can have several entries (duplicates
        in one .idx, one per version), and only what is at each one says
        which is current, so `_raw` tries them all."""
        k = ekey[:9]
        idx = self._indexes()
        first = self._bucket(k)
        out: list[tuple[int, int, int]] = []
        for bucket in [first] + [b for b in idx if b != first]:
            for ent, shape in idx.get(bucket, ()):
                for e in self._find(ent, ekey[:shape[0]], shape):
                    at = self._entry(e, shape)
                    if at not in out:
                        out.append(at)
        return out

    def _locate(self, ekey: bytes) -> tuple[int, int, int] | None:
        """The likeliest (archive, offset, size) of an encoding key."""
        at = self._locations(ekey)
        return at[0] if at else None

    @staticmethod
    def _find(ent: bytes, k: bytes, shape: tuple[int, int, int, int]) -> list[bytes]:
        """Every entry for key `k` (the entries are sorted by key, and the
        same key can come more than once)."""
        klen = shape[0]
        esz = klen + shape[1] + shape[2]
        lo, hi = 0, len(ent) // esz
        while lo < hi:  # the first entry not below k
            mid = (lo + hi) // 2
            if ent[mid * esz:mid * esz + klen] < k:
                lo = mid + 1
            else:
                hi = mid
        out = []
        while lo < len(ent) // esz and ent[lo * esz:lo * esz + klen] == k:
            out.append(ent[lo * esz:lo * esz + esz])
            lo += 1
        return out

    @staticmethod
    def _entry(e: bytes, shape: tuple[int, int, int, int] = (9, 5, 4, 30)) -> tuple[int, int, int]:
        """(archive, offset, size): the position big-endian, the archive in
        its top bits and the offset in its low `offset bits`; the size
        little-endian (it counts the archive's 30-byte header)."""
        klen, olen, slen, bits = shape
        pos = int.from_bytes(e[klen:klen + olen], "big")
        size = int.from_bytes(e[klen + olen:klen + olen + slen], "little")
        return pos >> bits, pos & ((1 << bits) - 1), size

    def _raw(self, ekey: bytes, limit: int = CASC_MAX_FILE, accept=None):
        """One encoded file: the first of its index entries that holds a
        BLTE file `accept` takes (it decodes and checks the content key,
        raising CascMissing to refuse; without it, the first BLTE file),
        after reading the indexes again once if none does and they changed
        on disk meanwhile. Returns what `accept` returns, else the bytes."""
        errs: list[CascMissing] = []
        for _ in range(2):
            errs = []
            for archive, offset, size in self._locations(ekey):
                try:
                    data = self._raw_at(ekey, archive, offset, size, limit)
                    return accept(data) if accept else data
                except CascMissing as e:
                    errs.append(e)
            if not self._reindex():
                break
        # The most telling reason: a decoded file that isn't its content
        # key says more than a stale entry next to it.
        errs.sort(key=lambda e: "stale" in str(e) or "not stored" in str(e))
        raise errs[0] if errs else CascMissing("not stored on this computer")

    def _raw_at(self, ekey: bytes, archive: int, offset: int, size: int, limit: int) -> bytes:
        if size <= 30:
            raise CascMissing(f"bad size in the index ({size} bytes)")
        if size > limit + 30:
            raise CascMissing(f"too large ({size} bytes, the limit is {limit})")
        p = self.data_dir / "data" / f"data.{archive:03d}"
        try:
            with p.open("rb") as f:
                f.seek(offset)
                raw = f.read(size)
        except OSError as e:
            raise CascMissing(f"can't read {p.name} ({e.strerror or e})") from None
        # Most entries start with a 30-byte header, then the BLTE file; some
        # point at the BLTE file itself (the owner's install, 2026-11-20:
        # every file the game downloaded on demand had two entries, one
        # with a header whose size field was 0, one 30 bytes on with no
        # header). Neither the header's key bytes nor its size field can be
        # trusted (wow.export skips the header unread). An entry with no
        # BLTE file at either place is stale: its space was reused (the
        # owner's third proof run: 9 of them). What proves a file is its
        # block checksums and its content key, checked once decoded.
        if raw[30:34] == b"BLTE":
            data = raw[30:]
        elif raw[:4] == b"BLTE":
            data = raw
        else:
            raise CascMissing("not stored on this computer (its index entry is stale)")
        if len(raw) != size or not data.strip(b"\0"):
            raise CascMissing("empty in the archive")
        return data

    # -- encoding: content key -> encoding key

    def _encoding(self):
        if self._enc is None:
            keys = (self.config.get("encoding") or "").split()
            if len(keys) < 2:
                raise CascError("the build config names no encoding file")
            def checked(data: bytes) -> Blte:
                b = Blte(data)
                if b.md5() != bytes.fromhex(keys[0]):
                    raise CascMissing("the encoding table doesn't match its content key (the launcher may be updating)")
                return b
            try:
                blte = self._raw(bytes.fromhex(keys[1]), CASC_MAX_SYSTEM, checked)
            except CascMissing as e:
                if "content key" in str(e):
                    raise CascError(str(e)) from None
                raise
            head = blte.read(0, 22)
            if head[:2] != b"EN":
                raise CascError("bad encoding file")
            ck, ek = head[3], head[4]
            page = struct.unpack_from(">H", head, 5)[0] * 1024
            pages = struct.unpack_from(">I", head, 9)[0]
            espec = struct.unpack_from(">I", head, 18)[0]
            if blte.size >= 0 and 22 + espec + pages * (ck + 16) > blte.size:  # client review L3
                raise CascError("bad encoding file (its page count runs past its end)")
            index = blte.read(22 + espec, pages * (ck + 16))
            firsts = [index[i * (ck + 16):i * (ck + 16) + ck] for i in range(pages)]
            self._enc = (blte, ck, ek, page, 22 + espec + pages * (ck + 16), firsts, {})
        return self._enc

    def ekey(self, ckey: bytes) -> bytes:
        blte, ck, ek, page, start, firsts, cache = self._encoding()
        i = bisect.bisect_right(firsts, ckey) - 1
        if i < 0:
            raise CascMissing("not in the encoding table")
        if i not in cache:
            raw = blte.read(start + i * page, page)
            entries, pos = {}, 0
            while pos + 6 + ck <= len(raw):
                count = raw[pos]
                if not count:
                    break
                key = raw[pos + 6:pos + 6 + ck]
                entries[key] = [raw[pos + 6 + ck + j * ek:pos + 6 + ck + (j + 1) * ek] for j in range(count)]
                pos += 6 + ck + count * ek
            cache[i] = entries
        hit = cache[i].get(ckey)
        if not hit:
            raise CascMissing("not in the encoding table")
        return hit[0]

    def ekeys(self, ckey: bytes) -> list[bytes]:
        """Every encoding of a content key (most have one; the install may
        hold any of them)."""
        self.ekey(ckey)
        blte, ck, ek, page, start, firsts, cache = self._encoding()
        return list(cache[bisect.bisect_right(firsts, ckey) - 1][ckey])

    # -- root: file id or name -> content key

    def _root_file(self, ck: str) -> bytes:
        """The root file, read once and checked against its content key."""
        if self._root is None:
            err = CascMissing("not stored on this computer")
            for ek in self.ekeys(bytes.fromhex(ck)):
                def checked(data: bytes) -> bytes:
                    out = Blte(data).read()
                    if hashlib.md5(out).digest() != bytes.fromhex(ck):
                        raise CascMissing("the root file doesn't match its content key (the launcher may be updating)")
                    return out
                try:
                    self._root = self._raw(ek, CASC_MAX_SYSTEM, checked)
                    break
                except CascMissing as e:
                    err = e
            else:
                raise err
        return self._root

    def content_keys(self, fdids: set[int], names: set[str] = frozenset()) -> tuple[dict[int, bytes], dict[str, int]]:
        """(file id -> content key, name -> file id) for the ones this build
        has, in this install's locale (or for every locale), never the
        low-violence copies."""
        ck = (self.config.get("root") or "").split()
        if not ck:
            raise CascError("the build config names no root file")
        scan = _RootScan(self, self._root_file(ck[0]), set(fdids), {jenkins96(n): n for n in names})
        while scan.pos + 12 <= len(scan.root):
            scan.block()
        found, named = scan.found, scan.named
        for f in scan.want - set(found):
            if self.options(f):  # only another locale's copy
                found[f] = self.options(f)[0]
        return found, named

    def _variant(self, fid: int, loc: int, content: int, ckey: bytes) -> None:
        v = self.variants.setdefault(fid, [])
        if (loc, content, ckey) not in v:
            v.append((loc, content, ckey))

    def options(self, fid: int) -> list[bytes]:
        """The content keys worth trying for a file id, best first: this
        locale's, this platform's (then either platform's, then the other
        one's), never a low-violence copy, another locale's only when this
        locale has none. A file can have several root entries, and only
        one of them may be on this computer."""
        plat = CASC_MACOS if sys.platform == "darwin" else CASC_WINDOWS
        def rank(v):
            loc, content, _ = v
            both = CASC_WINDOWS | CASC_MACOS
            return (0 if loc & self.locale else 1,
                    0 if content & plat else 1 if not content & both else 2,
                    1 if content & CASC_DO_NOT_LOAD else 0)
        out: list[bytes] = []
        usable = [v for v in self.variants.get(fid, ()) if not v[1] & CASC_LOW_VIOLENCE]
        mine = [v for v in usable if v[0] & self.locale]
        for v in sorted(mine or usable, key=rank):  # another locale's only when this one has none
            if v[2] not in out:
                out.append(v[2])
        return out

    def read_file(self, fid: int, table: bool = False) -> tuple[bytes, bytes]:
        """(content, its content key): the first of the file id's root
        entries, and of each one's encodings, this computer has."""
        errs: list[CascMissing] = []
        for ck in self.options(fid):
            try:
                return self.read(ck, table), ck
            except CascMissing as e:
                errs.append(e)
        raise errs[0] if errs else CascMissing("not in this build")

    def read(self, ckey: bytes, table: bool = False) -> bytes:
        """One file's content, checked against its content key. `table`: a
        client table, whose encrypted blocks read as zeros (Blte); its
        plain blocks are still checked one by one, and `self.blanked`
        collects the content keys that came out partial."""
        def checked(raw: bytes) -> bytes:
            blte = Blte(raw, blank_encrypted=table, limit=CASC_MAX_FILE)
            data = blte.read()
            if len(data) > CASC_MAX_FILE:
                raise CascMissing("too large")
            if blte.blanked:
                self.blanked.add(ckey)
            elif hashlib.md5(data).digest() != ckey:
                raise CascMissing("doesn't match its content key (the launcher may be updating)")
            return data
        err = CascMissing("not stored on this computer")
        for ek in self.ekeys(ckey):
            try:
                return self._raw(ek, CASC_MAX_FILE, checked)
            except CascMissing as e:
                err = e
        raise err


def model_refs(data: bytes) -> set[int]:
    """The files a model (.m2) or skeleton (.skel) names that the 3D view
    draws with it: the first skin, its textures, its skeleton or parent
    skeleton, and the .anim files of the animations it plays (CASC_ANIMATIONS)."""
    out: set[int] = set()
    pos = 0
    while pos + 8 <= len(data):
        tag, n = data[pos:pos + 4], struct.unpack_from("<I", data, pos + 4)[0]
        body = data[pos + 8:pos + 8 + n]
        if tag == b"SFID" and len(body) >= 4:
            out.add(struct.unpack_from("<I", body, 0)[0])  # the most detailed skin
        elif tag in (b"TXID", b"SKID"):
            out.update(struct.unpack_from(f"<{len(body) // 4}I", body))
        elif tag == b"AFID":
            for k in range(0, len(body) - 7, 8):
                anim, _sub, fid = struct.unpack_from("<HHI", body, k)
                if anim in CASC_ANIMATIONS:
                    out.add(fid)
        elif tag == b"SKPD" and len(body) >= 12:
            out.add(struct.unpack_from("<I", body, 8)[0])  # the parent skeleton
        pos += 8 + n
    out.discard(0)
    return out


class _RootScan:
    """One pass over a CASC root file (Casc.content_keys): its blocks, each a
    run of file ids sharing a locale and content flags, with their content
    keys and, when named, their name hashes. Both layouts: the modern one
    (CASC_ROOT_MAGIC, 8.2 on) and the pre-8.2 (content key, name hash) pairs."""

    def __init__(self, casc: Casc, root: bytes, want: set[int], hashes: dict[int, str]):
        self.casc, self.root, self.want, self.hashes = casc, root, want, hashes
        self.found: dict[int, bytes] = {}
        self.named: dict[str, int] = {}
        self.pos = 0
        self.modern = len(root) >= 4 and struct.unpack_from("<I", root, 0)[0] == CASC_ROOT_MAGIC
        self.version, self.nameless = 0, False
        if self.modern:
            hsize, version = struct.unpack_from("<II", root, 4)
            if hsize == 0x18:
                total, nnamed = struct.unpack_from("<II", root, 12)
            else:
                total, nnamed, hsize, version = hsize, version, 12, 0
            if version not in (0, 1, 2):
                raise CascError(f"unknown root version {version}")
            self.version, self.nameless, self.pos = version, total != nnamed, hsize

    def block(self) -> None:
        root = self.root
        n = struct.unpack_from("<I", root, self.pos)[0]
        if self.modern and self.version == 2:
            loc, c1, c2 = struct.unpack_from("<III", root, self.pos + 4)
            content = c1 | c2 | (root[self.pos + 16] << 17)
            self.pos += 17
        else:
            content, loc = struct.unpack_from("<II", root, self.pos + 4)
            self.pos += 12
        deltas = struct.unpack_from(f"<{n}i", root, self.pos)
        self.pos += 4 * n
        ids, cur = [], 0
        for d in deltas:
            cur += d
            ids.append(cur)
            cur += 1
        use = bool(loc & self.casc.locale) and not content & CASC_LOW_VIOLENCE
        if self.modern:
            self._modern(n, ids, loc, content, use)
        else:
            self._legacy(n, ids, loc, content, use)

    def _modern(self, n: int, ids: list[int], loc: int, content: int, use: bool) -> None:
        root, casc = self.root, self.casc
        keys_at = self.pos
        self.pos += 16 * n
        hashed = not (self.nameless and content & CASC_NO_NAME_HASH)
        hash_at = self.pos
        if hashed:
            self.pos += 8 * n
        for i, f in enumerate(ids):
            if f in self.want:
                casc._variant(f, loc, content, root[keys_at + 16 * i:keys_at + 16 * i + 16])
        if not use:
            return
        for i, f in enumerate(ids):
            if f in self.want and f not in self.found:
                self.found[f] = root[keys_at + 16 * i:keys_at + 16 * i + 16]
        if hashed and self.hashes:
            block = struct.unpack_from(f"<{n}Q", root, hash_at)
            for i, h in enumerate(block):
                name = self.hashes.get(h)
                if name and name not in self.named:
                    self.named[name] = ids[i]
                    self.found.setdefault(ids[i], root[keys_at + 16 * i:keys_at + 16 * i + 16])
                    casc._variant(ids[i], loc, content, root[keys_at + 16 * i:keys_at + 16 * i + 16])

    def _legacy(self, n: int, ids: list[int], loc: int, content: int, use: bool) -> None:
        root, casc = self.root, self.casc
        at = self.pos
        self.pos += 24 * n
        for i, f in enumerate(ids):
            if f in self.want:
                casc._variant(f, loc, content, root[at + 24 * i:at + 24 * i + 16])
        if not use:
            return
        for i, f in enumerate(ids):
            rec = root[at + 24 * i:at + 24 * i + 24]
            if f in self.want and f not in self.found:
                self.found[f] = rec[:16]
            name = self.hashes.get(struct.unpack_from("<Q", rec, 16)[0]) if self.hashes else None
            if name and name not in self.named:
                self.named[name] = f
                self.found.setdefault(f, rec[:16])
                casc._variant(f, loc, content, rec[:16])


def casc_files(casc: Casc, fdids, tables=(), follow: bool = True, max_files: int = 4000,
               max_bytes: int = 512 * 1024 * 1024) -> tuple[dict[int, bytes], dict[str, int], dict[int | str, str]]:
    """Read `fdids` and the client tables `tables` from the install, plus,
    with `follow`, what each model and skeleton names (model_refs). Tables
    are names (ChrModel...) or a mapping name -> file id: Forever's root
    has no names, so only the file id finds them there (the server sends
    it). (file id -> bytes, table -> its file id, what is missing -> why;
    a table with encrypted rows is read with them blank and listed there
    too.)"""
    ids = dict(tables) if isinstance(tables, dict) else {}
    names = {db2_path(t): t for t in tables if not ids.get(t)}
    want = {int(f) for f in fdids if int(f) > 0} | {int(f) for f in ids.values() if f}
    keys, named = casc.content_keys(want, set(names))
    got: dict[int, bytes] = {}
    missing: dict[int | str, str] = {}
    by_table = {names[n]: f for n, f in named.items()}
    by_table.update({t: int(f) for t, f in ids.items() if f and int(f) in keys})
    for t in tables:
        if t not in by_table:
            missing[t] = "not in this build"
    table_ids = set(by_table.values())
    level = sorted(want | set(by_table.values()))
    seen = set(level)
    total = 0
    while level:  # one pass over the root per level of references
        more: set[int] = set()
        for fid in level:
            if len(got) >= max_files or total >= max_bytes:
                missing[fid] = "over the run's limit"
                continue
            if keys.get(fid) is None:
                missing[fid] = "not in this build"
                continue
            try:
                data, key = casc.read_file(fid, table=fid in table_ids)
            except CascMissing as e:
                missing[fid] = str(e)
                continue
            got[fid] = data
            if key in casc.blanked:
                missing[fid] = "partly encrypted: those rows left blank"
            total += len(data)
            if follow and data[:4] in (b"MD21", b"SKL1"):
                more |= model_refs(data) - seen
        seen |= more
        if more:
            keys.update(casc.content_keys(more)[0])
        level = sorted(more)
    return got, by_table, missing


def casc_kind(data: bytes) -> str:
    return CASC_KINDS.get(data[:4], "bin")


def casc_extract(root: Path, out: Path, fdids, tables, follow: bool = True) -> dict:
    """--casc-extract: the files to a folder, one per file id
    (<id>.<kind>, tables as <Name>.db2), and manifest.json. Read-only on the
    install. For a check by hand; the shipper's own run uploads instead."""
    casc = Casc(root)
    got, by_table, missing = casc_files(casc, fdids, tables, follow)
    out.mkdir(parents=True, exist_ok=True)
    table_of = {f: t for t, f in by_table.items()}
    files = {}
    for fid, data in sorted(got.items()):
        kind = casc_kind(data)
        name = f"{table_of[fid]}.db2" if fid in table_of else f"{fid}.{kind}"
        (out / name).write_bytes(data)
        files[str(fid)] = {"name": name, "kind": kind, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    manifest = {"product": casc.product, "version": casc.version, "build_key": casc.build_key,
                "locale": casc.locale_name, "tables": by_table, "files": files,
                "missing": {str(k): v for k, v in sorted(missing.items(), key=lambda kv: str(kv[0]))}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def casc_diagnose(root: Path, fdids=()) -> list[str]:
    """--casc-diagnose: the storage's structure, never a file's contents:
    the local indexes per bucket and their headers, the archives' sizes, and
    where the encoding table is (its key's first 9 bytes, the entries that
    name it in every index version, what the archive header there says)."""
    out: list[str] = []
    try:
        casc = Casc(root)
    except CascError as e:
        return [f"install: {e}"]
    out.append(f"install: {casc.product} {casc.version}, locale {casc.locale_name}, platform {sys.platform}")
    out += _diagnose_folders(casc)
    files = casc._index_files()
    out.append(f"indexes: {sum(len(v) for v in files.values())} .idx files in {len(files)} buckets")
    for bucket in sorted(files):
        vers = [v for v, _ in files[bucket]]
        try:
            raw = files[bucket][0][1].read_bytes()
            h = casc._index_header(raw)
            ent, shape = casc._index_entries(raw)
            esz = shape[0] + shape[1] + shape[2]
            keys = [ent[i:i + shape[0]] for i in range(0, len(ent), esz)]
            out.append(
                f"  bucket {bucket:02x}: versions {', '.join(f'{v:08x}' for v in vers)}; newest: header {h['header_size']}"
                f" v{h['version']} bucket {h['bucket']:02x} extra {h['extra']} size/pos/key bytes {h['size_len']}/"
                f"{h['pos_len']}/{h['key_len']} offset bits {h['offset_bits']} segment {h['segment']};"
                f" {h['length']} entry bytes ({h['length'] % esz} left over), {len(keys)} entries,"
                f" {'sorted' if keys == sorted(keys) else 'NOT sorted'}, file {len(raw)} bytes")
        except (OSError, struct.error) as e:
            out.append(f"  bucket {bucket:02x}: versions {vers}; unreadable ({e})")
    data = sorted((casc.data_dir / "data").glob("data.[0-9][0-9][0-9]"))
    out.append(f"archives: {len(data)} data.NNN files, largest {max((p.stat().st_size for p in data), default=0)} bytes")
    keys = (casc.config.get("encoding") or "").split()
    out.append(f"build config: encoding has {len(keys)} keys, encoding-size {casc.config.get('encoding-size') or '?'}")
    if len(keys) < 2:
        return out
    out += _diagnose_key(casc, files, "encoding", bytes.fromhex(keys[1]))
    try:
        for ek in casc.ekeys(bytes.fromhex((casc.config.get("root") or "").split()[0])):
            out += _diagnose_key(casc, files, "root", ek)
    except (CascError, CascMissing, struct.error, ValueError, IndexError) as e:
        out.append(f"root key: {type(e).__name__}: {e}")
    for what, step in (("encoding table", lambda: casc._encoding()), ("root", lambda: casc.content_keys(set()))):
        try:
            step()
            out.append(f"{what}: reads")
        except (CascError, CascMissing, struct.error, ValueError, IndexError) as e:
            out.append(f"{what}: {type(e).__name__}: {e}")
    try:
        keys, _ = casc.content_keys({int(f) for f in fdids})
    except (CascError, CascMissing) as e:
        return [*out, f"file ids: {e}"]
    for fid in sorted({int(f) for f in fdids}):
        variants = casc.variants.get(fid, [])
        if not variants:
            out.append(f"file {fid}: not in the root")
            continue
        out.append(f"file {fid}: {len(variants)} root entries, {len(casc.options(fid))} worth trying")
        for n, (loc, content, ck) in enumerate(variants):
            tag = f"file {fid} root {n + 1}/{len(variants)} locale 0x{loc:08x} flags 0x{content:08x}"
            try:
                eks = casc.ekeys(ck)
            except CascMissing as e:
                out.append(f"{tag}: {e}")
                continue
            for m, ek in enumerate(eks):
                out.append(f"{tag} encoding {m + 1}/{len(eks)}: {_diagnose_entry(casc, ek)}")
    return out


def _diagnose_folders(casc: Casc) -> list[str]:
    """What the storage folder holds, by folder: file counts, sizes, kinds
    and the newest change (a client that keeps what it downloads somewhere
    else shows there). Names Blizzard gives its folders only."""
    out = []
    base = casc.data_dir
    try:
        dirs = sorted(p for p in base.iterdir() if p.is_dir())
    except OSError as e:
        return [f"storage folder: unreadable ({e.strerror or e})"]
    for d in dirs:
        n = size = newest = 0
        kinds: dict[str, int] = {}
        try:
            for p in d.rglob("*"):
                if p.is_file():
                    st = p.stat()
                    n += 1
                    size += st.st_size
                    newest = max(newest, st.st_mtime)
                    k = "data.NNN" if re.fullmatch(r"data\.\d{3}", p.name) else p.suffix.lower() or "(none)"
                    kinds[k] = kinds.get(k, 0) + 1
        except OSError:
            pass
        when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(newest)) if newest else "-"
        top = ", ".join(f"{k} {v}" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])[:6])
        out.append(f"folder Data/{d.name}: {n} files, {size} bytes, newest change {when} UTC; {top}")
    return out


def _diagnose_key(casc: Casc, files: dict, what: str, ek: bytes) -> list[str]:
    """Every entry naming one key in every index version, and what the
    archive header there says."""
    out = [f"{what} key (first 9 bytes) {ek[:9].hex()}, bucket {casc._bucket(ek[:9]):02x}"]
    for bucket in sorted(files):
        for ver, p in files[bucket]:
            try:
                ent, shape = casc._index_entries(p.read_bytes())
            except (OSError, struct.error):
                continue
            for e in casc._find(ent, ek[:shape[0]], shape):
                archive, offset, size = casc._entry(e, shape)
                d = casc.data_dir / "data" / f"data.{archive:03d}"
                dsize = d.stat().st_size if d.is_file() else -1
                line = (f"  in bucket {bucket:02x} version {ver:08x}: position bytes"
                        f" {e[shape[0]:shape[0] + shape[1]].hex()} size bytes {e[shape[0] + shape[1]:].hex()}"
                        f" -> archive {archive} offset {offset} size {size}; data.{archive:03d} is {dsize} bytes,"
                        f" {'fits' if 0 <= offset + size <= dsize else 'DOES NOT FIT'}")
                if 0 <= offset + 30 <= dsize:
                    with d.open("rb") as f:
                        f.seek(offset)
                        head = f.read(34)
                    hsz = struct.unpack_from("<I", head, 16)[0] if len(head) >= 20 else -1
                    line += (f"; archive header: key {'matches' if head[:16] == ek[::-1] else 'differs'} (reversed),"
                             f" size field {hsz} ({'matches' if hsz == size else 'differs'}),"
                             f" BLTE after it: {'yes' if head[30:34] == b'BLTE' else 'no'}")
                out.append(line)
    if len(out) == 1:
        out.append("  in no index")
    return out


def _diagnose_entry(casc: Casc, ek: bytes) -> str:
    """Where one encoded file sits and what its headers say, no contents:
    every entry the indexes have for it."""
    places = casc._locations(ek)
    if not places:
        return "in no index"
    lines = [_diagnose_place(casc, ek, *at) for at in places]
    return lines[0] if len(lines) == 1 else f"{len(lines)} entries: " + " | ".join(lines)


def _diagnose_place(casc: Casc, ek: bytes, archive: int, offset: int, size: int) -> str:
    d = casc.data_dir / "data" / f"data.{archive:03d}"
    dsize = d.stat().st_size if d.is_file() else -1
    line = f"archive {archive} offset {offset} size {size}, {'fits' if 0 <= offset + size <= dsize else 'DOES NOT FIT'}"
    if not 30 < size <= CASC_MAX_FILE + 30 or offset + size > dsize:
        return line
    with d.open("rb") as f:
        f.seek(offset)
        raw = f.read(size)
    hsz = struct.unpack_from("<I", raw, 16)[0]
    body = raw[30:]
    if body[:4] != b"BLTE" and raw[:4] == b"BLTE":  # an entry with no header
        body = raw
        line += "; no header, BLTE at the entry"
    line += (f"; header key {'matches' if raw[:16] == ek[::-1] else 'differs'}, size field"
             f" {'matches' if hsz == size else f'differs ({hsz})'}; body: {body[:4] == b'BLTE' and 'BLTE' or 'not BLTE'},"
             f" {100 * body.count(0) // max(len(body), 1)}% zero bytes")
    if body[:4] == b"BLTE":
        try:
            b = Blte(body)
            modes: dict[str, int] = {}
            for off, _comp, _dec, _md5 in b.blocks:
                m = body[off:off + 1].decode("latin-1")
                modes[m] = modes.get(m, 0) + 1
            line += ", blocks " + " ".join(f"{k}x{v}" for k, v in sorted(modes.items()))
        except CascMissing as e:
            line += f", {e}"
    return line

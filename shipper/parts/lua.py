from __future__ import annotations

import re
from pathlib import Path

from .common import log

# ---------------------------------------------------------------------------
# SavedVariables: a Lua table reader (the subset the client writes)
# ---------------------------------------------------------------------------

_NUM = re.compile(rb"-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")
_NAME = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*")
_PLAIN = re.compile(rb'[^"\'\\]+')
_ESC = {ord("n"): b"\n", ord("t"): b"\t", ord("r"): b"\r", ord("a"): b"\a", ord("b"): b"\b",
        ord("f"): b"\f", ord("v"): b"\v", ord("\\"): b"\\", ord('"'): b'"', ord("'"): b"'",
        ord("\n"): b"\n"}


class LuaError(ValueError):
    pass


class LuaReader:
    """raw=True keeps strings as bytes: Auctionator stores binary CBOR in them."""

    def __init__(self, data: bytes, raw: bool = False):
        self.s, self.i, self.raw = data, 0, raw

    def _ws(self) -> None:
        s, n = self.s, len(self.s)
        while self.i < n:
            c = s[self.i]
            if c in b" \t\r\n":
                self.i += 1
            elif s.startswith(b"--", self.i):
                if s.startswith(b"--[[", self.i):
                    j = s.find(b"]]", self.i)
                    self.i = n if j < 0 else j + 2
                else:
                    j = s.find(b"\n", self.i)
                    self.i = n if j < 0 else j + 1
            else:
                return

    def _expect(self, ch: bytes) -> None:
        self._ws()
        if not self.s.startswith(ch, self.i):
            raise LuaError(f"expected {ch!r} at byte {self.i}")
        self.i += len(ch)

    def document(self) -> dict:
        out = {}
        while True:
            self._ws()
            if self.i >= len(self.s):
                return out
            m = _NAME.match(self.s, self.i)
            if not m:
                raise LuaError(f"expected a name at byte {self.i}")
            self.i = m.end()
            self._expect(b"=")
            out[m.group().decode()] = self.value()
            self._ws()
            if self.s.startswith(b";", self.i):
                self.i += 1

    def value(self):
        self._ws()
        s, i = self.s, self.i
        if i >= len(s):
            raise LuaError("unexpected end")
        c = s[i]
        if c == ord("{"):
            return self._table()
        if c in (ord('"'), ord("'")):
            return self._string()
        for word, val in ((b"true", True), (b"false", False), (b"nil", None)):
            if s.startswith(word, i) and not s[i + len(word):i + len(word) + 1].isalnum():
                self.i = i + len(word)
                return val
        for word, val in ((b"-inf", float("-inf")), (b"inf", float("inf")), (b"-nan", float("nan")),
                          (b"nan", float("nan"))):
            if s.startswith(word, i):
                self.i = i + len(word)
                return val
        m = _NUM.match(s, i)
        if not m:
            raise LuaError(f"unexpected {s[i:i + 20]!r} at byte {i}")
        self.i = m.end()
        t = m.group()
        if t.lower().startswith((b"0x", b"-0x")):
            return int(t, 16)
        if re.fullmatch(rb"-?\d+", t):
            return int(t)
        return float(t)

    def _string(self) -> str:
        s = self.s
        q = s[self.i]
        self.i += 1
        buf = bytearray()
        while True:
            m = _PLAIN.match(s, self.i)
            if m:
                buf += m.group()
                self.i = m.end()
            if self.i >= len(s):
                raise LuaError("unterminated string")
            c = s[self.i]
            if c == q:
                self.i += 1
                return bytes(buf) if self.raw else buf.decode("utf-8", errors="replace")
            if c != ord("\\"):  # the other quote character
                buf.append(c)
                self.i += 1
                continue
            e = s[self.i + 1]
            if e in _ESC:
                buf += _ESC[e]
                self.i += 2
            elif 48 <= e <= 57:
                m = re.match(rb"\d{1,3}", s[self.i + 1:self.i + 4])
                buf.append(int(m.group()) & 0xFF)
                self.i += 1 + len(m.group())
            elif e == ord("x"):
                buf.append(int(s[self.i + 2:self.i + 4], 16))
                self.i += 4
            elif e == ord("z"):
                self.i += 2
                while self.i < len(s) and s[self.i] in b" \t\r\n":
                    self.i += 1
            elif e == ord("u"):
                j = s.index(b"}", self.i)
                buf += chr(int(s[self.i + 3:j], 16)).encode()
                self.i = j + 1
            else:
                buf.append(e)
                self.i += 2

    def _table(self) -> dict:
        self.i += 1  # {
        out: dict = {}
        n = 0
        while True:
            self._ws()
            s = self.s
            if s.startswith(b"}", self.i):
                self.i += 1
                return out
            if s.startswith(b"[", self.i):
                self.i += 1
                key = self.value()
                self._expect(b"]")
                self._expect(b"=")
                out[key] = self.value()
            else:
                m = _NAME.match(s, self.i)
                j = m.end() if m else -1
                k = j
                while 0 <= k < len(s) and s[k] in b" \t\r\n":
                    k += 1
                if m and s.startswith(b"=", k) and not s.startswith(b"==", k):
                    self.i = k + 1
                    out[m.group().decode()] = self.value()
                else:
                    n += 1
                    out[n] = self.value()
            self._ws()
            if self.s[self.i:self.i + 1] in (b",", b";"):
                self.i += 1


def read_sv(path: Path, raw: bool = False) -> dict | None:
    """The globals of one SavedVariables file, None when absent or unreadable."""
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        return LuaReader(data, raw).document()
    # RecursionError (tables nested thousands deep), TypeError (a table used
    # as a key), OverflowError (a huge \u{} escape): one odd file is skipped,
    # never the run (client review 2026-11-20, M1).
    except (LuaError, IndexError, ValueError, RecursionError, TypeError, OverflowError) as e:
        log(f"cannot parse {path.name}: {type(e).__name__}: {str(e)[:200]}")
        return None


def read_sv_versions(path: Path, raw: bool = False) -> list[dict]:
    """The file and the client's previous copy (.bak), newest first."""
    out = []
    for p in (path, path.with_name(path.name + ".bak")):
        d = read_sv(p, raw)
        if d is not None:
            out.append(d)
    return out


def _lua_list(v) -> list:
    """A Lua array as read_sv keeps it ({1: ..., 2: ...}), in order."""
    if not isinstance(v, dict):
        return []
    return [v[k] for k in sorted(k for k in v if isinstance(k, int))]

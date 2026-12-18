from __future__ import annotations

import struct

# ---------------------------------------------------------------------------
# CBOR (RFC 8949): Auctionator serializes its price database with
# C_EncodingUtil.SerializeCBOR. Lua strings come out as byte strings.
# ---------------------------------------------------------------------------

class CborError(ValueError):
    pass


def cbor_decode(data: bytes):
    def item(i: int):
        if i >= len(data):
            raise CborError("truncated")
        ib = data[i]
        mt, ai = ib >> 5, ib & 31
        i += 1
        if mt == 7:
            if ai == 20:
                return False, i
            if ai == 21:
                return True, i
            if ai in (22, 23):
                return None, i
            if ai == 25:
                return struct.unpack(">e", data[i:i + 2])[0], i + 2
            if ai == 26:
                return struct.unpack(">f", data[i:i + 4])[0], i + 4
            if ai == 27:
                return struct.unpack(">d", data[i:i + 8])[0], i + 8
            raise CborError(f"simple value {ai} at byte {i - 1}")
        if ai < 24:
            n = ai
        elif ai in (24, 25, 26, 27):
            size = 1 << (ai - 24)
            n = int.from_bytes(data[i:i + size], "big")
            i += size
        elif ai == 31:
            n = None  # indefinite length, up to a 0xff break
        else:
            raise CborError(f"bad length {ai} at byte {i - 1}")
        if mt == 0:
            return n, i
        if mt == 1:
            return -1 - n, i
        if mt in (2, 3):
            if n is None:
                parts = []
                while data[i] != 0xFF:
                    part, i = item(i)
                    parts.append(part)
                return "".join(parts), i + 1
            return data[i:i + n].decode("utf-8", errors="replace"), i + n
        if mt == 4:
            out = []
            while (n is None and data[i] != 0xFF) or (n is not None and len(out) < n):
                v, i = item(i)
                out.append(v)
            return out, (i + 1 if n is None else i)
        if mt == 5:
            m = {}
            count = 0
            while (n is None and data[i] != 0xFF) or (n is not None and count < n):
                k, i = item(i)
                v, i = item(i)
                m[k] = v
                count += 1
            return m, (i + 1 if n is None else i)
        if mt == 6:
            return item(i)  # a tag: keep the tagged value
        raise CborError(f"major type {mt}")

    try:
        return item(0)[0]
    except (IndexError, struct.error, RecursionError, OverflowError) as e:
        raise CborError(f"{type(e).__name__}: {str(e)[:200]}") from None

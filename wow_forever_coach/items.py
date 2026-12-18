"""Item names and qualities for the loot history.

Loot records carry item ids only. Forever's own ItemSparse table (wago.tools,
the `wowf` product, as wow_forever_coach.character3d reads Item for the 3D view) names
the items Forever changed and gives their quality; kept on disk, checked for a newer build
once a day at most. Without it (no network, wago.tools down, WOW_ITEMS=off),
Polestar's gear data names what it knows (wow_forever_coach.gear), then forever-db
(wow_forever_coach.forever), with no quality.

Environment: WOW_ITEMS (on | off), MODEL3D_CACHE_DIR (the cache folder, shared
with the 3D view), MODEL3D_WAGO_URL and MODEL3D_PRODUCT (the upstream, tests).
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from wow_forever_coach import forever
from wow_forever_coach.upstream import Upstream, build_of, builds_url, table_url
from wow_forever_coach.upstream import write_file as _write

DAY = 86400


class Items:
    def __init__(self, wago_url: str, product: str, cache: Path | None, on: bool = True):
        self.wago = wago_url.rstrip("/")
        self.product = product
        self.file = cache / "item-names.json" if cache else None
        self.on = on
        self.table: dict[int, tuple[str, int]] = {}
        self.build = ""
        self.checked = 0.0
        self.lock = threading.Lock()

    def get(self, item_id: int) -> tuple[str | None, int | None]:
        """(name, quality 0-5), either None when unknown."""
        self._load()
        hit = self.table.get(item_id)
        if hit:
            return hit
        from wow_forever_coach.gear import refdata as gearrefdata

        with contextlib.suppress(Exception):
            ref = gearrefdata.reference()
            info = ref.item(item_id) or {}
            return ((ref.data.get("names") or {}).get(str(item_id)) or forever.item_name(item_id),
                    info.get("quality"))
        return forever.item_name(item_id), None

    def _load(self) -> None:
        if not self.on or (self.table and time.time() - self.checked < DAY):
            return
        with self.lock:
            if self.table and time.time() - self.checked < DAY:
                return
            if not self.table and self.file and self.file.is_file():
                with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                    d = json.loads(self.file.read_text(encoding="utf-8"))
                    self.table = {int(k): (v[0], int(v[1])) for k, v in d["items"].items()}
                    self.build, self.checked = d["build"], float(d["checked"])
                if self.table and time.time() - self.checked < DAY:
                    return
            from wow_forever_coach import upstream

            if upstream.fetch_later(self, self.refresh, self.file):  # a serving process: never in a request
                return
            self._keep(self._download())

    def refresh(self) -> None:
        """The table from wago.tools, then kept (fetch_later's work: the
        download outside the lock, so a reader never waits on it)."""
        got = self._download()
        with self.lock:
            self._keep(got)

    def _download(self) -> tuple[str, dict] | None:
        from wow_forever_coach.upstream import fetch

        try:
            build = build_of(fetch(builds_url(self.wago, self.product)))
            if build == self.build and self.table:
                return build, self.table
            body = fetch(table_url(self.wago, "ItemSparse", build), timeout=120)
            if not body:
                raise Upstream(f"wago.tools has no ItemSparse table for {build}")
            rows = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
            return build, {int(r["ID"]): (r.get("Display_lang") or "", int(r.get("OverallQualityID") or 0))
                           for r in rows if (r.get("ID") or "").isdigit()}
        except (Upstream, ValueError, KeyError, TypeError):
            return None  # keep what we have (or the gear data's names); try again tomorrow

    def _keep(self, got: tuple[str, dict] | None) -> None:
        """Under the lock: the downloaded table in, and on disk."""
        if got is not None:
            self.build, self.table = got
        self.checked = time.time()
        if self.file and self.table:
            with contextlib.suppress(OSError):
                _write(self.file, json.dumps({"build": self.build, "checked": self.checked,
                                              "items": {str(k): list(v) for k, v in self.table.items()}},
                                             separators=(",", ":")).encode())


_shared: Items | None = None
_guard = threading.Lock()


def shared() -> Items:
    global _shared
    with _guard:
        if _shared is None:
            env = os.environ
            cache = Path(env.get("MODEL3D_CACHE_DIR") or Path(tempfile.gettempdir()) / "wow-forever-coach-model3d")
            try:
                cache.mkdir(parents=True, exist_ok=True)
            except OSError:
                cache = None
            from wow_forever_coach.upstream import PRODUCT, WAGO_URL, allow

            _shared = Items(allow(env.get("MODEL3D_WAGO_URL", WAGO_URL)), env.get("MODEL3D_PRODUCT", PRODUCT), cache,
                            on=env.get("WOW_ITEMS", "on").strip().lower() not in ("off", "0", "false", "no"))
        return _shared

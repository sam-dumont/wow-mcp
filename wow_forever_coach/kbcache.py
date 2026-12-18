"""What the readers built from the knowledge base, dropped together when it changes (wow_forever_coach.kb.api: a write,
or another KB file in use). A reader that keeps something it read from the KB registers how to drop it."""

from __future__ import annotations

from collections.abc import Callable

_CLEAR: list[Callable[[], None]] = []


def register(fn: Callable[[], None]) -> Callable[[], None]:
    """fn drops one reader's cache (an lru_cache's cache_clear, a dict's clear); returns fn (usable as a
    decorator)."""
    _CLEAR.append(fn)
    return fn


def cached(fn):
    """functools.cache, dropped with the KB."""
    import functools

    c = functools.cache(fn)
    register(c.cache_clear)
    return c


def clear() -> None:
    for fn in _CLEAR:
        fn()

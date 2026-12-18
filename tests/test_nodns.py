"""A test's host that cannot exist never reaches the machine's resolver
(tests/nodns.py): the lookup is a C call nothing can interrupt, and a
resolver that takes its time stalls a CI part with no test to blame."""

from __future__ import annotations

import socket

import pytest

from tests import nodns
from wow_forever_coach import stores


@pytest.fixture
def asked(monkeypatch):
    """The names that reach the real getaddrinfo, which answers nothing here."""
    names: list = []
    monkeypatch.setattr(nodns, "_getaddrinfo", lambda host, *a, **k: names.append(host) or [])
    return names


def test_a_host_that_cannot_exist_fails_without_a_resolver(asked):
    assert socket.getaddrinfo is nodns.getaddrinfo  # tests/conftest.py installed it
    for host in ("vl.invalid", "independent-check.invalid", "unused", "x", "vl", "vl.internal", "a.test",
                 "b.example.", b"vl.invalid"):
        with pytest.raises(socket.gaierror):
            socket.getaddrinfo(host, 80)
    assert asked == []


def test_every_other_name_is_looked_up_as_before(asked):
    names = ["127.0.0.1", "::1", "localhost", "wago.tools", socket.gethostname(), "", None]
    for host in names:
        socket.getaddrinfo(host, 80)
    assert asked == names


def test_a_store_that_is_not_there_is_a_source_error_as_before(asked):
    with pytest.raises(stores.SourceError, match="vl.invalid"):
        stores.http_get("http://vl.invalid/select/logsql/query", {"query": "*"})
    assert asked == []

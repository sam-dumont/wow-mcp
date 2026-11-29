"""No test waits on a resolver for a host that cannot exist.

Tests name stores that are not there on purpose (`http://vl.invalid`,
`http://unused`): the read fails and the code under test goes on without
it. The failure used to come from the machine's resolver, asked through
getaddrinfo: a C call that neither Python nor pytest-timeout can interrupt.
48 tests of one CI part made 101 such lookups, 3 ms each on a laptop, and
as long as the runner's resolver cares to take on CI (a part once stood
still for 15 minutes with no test over its 300 s, 2026-11-29: the cause was
never seen, this was the one place found that can do it).

Here such a name fails at once, as a resolver that answers "no such name"
does (socket.gaierror), and no resolver is asked. Every other name goes to
the real getaddrinfo: addresses, localhost, this machine, real hosts.
In this process only: a child a test starts keeps the machine's resolver.
"""

from __future__ import annotations

import ipaddress
import socket

# Reserved, never delegated: RFC 6761's three, and ICANN's private-use
# .internal (tests/test_public_scan.py's RESERVED_SUFFIXES names them too).
ABSENT = (".invalid", ".test", ".example", ".internal")

_getaddrinfo = socket.getaddrinfo


def cannot_exist(host) -> bool:
    """Whether no resolver holds `host`: a name under a reserved suffix, or
    a single label that is neither localhost nor this machine."""
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str) or not host:
        return False  # None and "": the wildcard address
    name = host.rstrip(".").lower()
    me = socket.gethostname().lower()
    if name in ("localhost", me) or name.endswith(".localhost") or name.startswith(me + "."):
        return False
    try:
        ipaddress.ip_address(name.strip("[]").split("%")[0])
        return False
    except ValueError:
        pass
    return name.endswith(ABSENT) or "." not in name


def getaddrinfo(host, *args, **kwargs):
    if cannot_exist(host):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
    return _getaddrinfo(host, *args, **kwargs)


def install() -> None:
    socket.getaddrinfo = getaddrinfo

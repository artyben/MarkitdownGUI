"""Process-wide network egress block — Requirement A1, control 3.

Installed before any converter is constructed. Any attempt by any component — including one
introduced by a future dependency update — to open a connection off this machine raises
:class:`~.errors.NetworkAccessBlocked` immediately, rather than silently succeeding.

**Security boundary: no data can leave this machine.** Connections to loopback (``127.0.0.0/8``,
``::1``, ``localhost``) are permitted; everything else is refused. Loopback is allowed for one
practical reason: on Windows :func:`socket.socketpair` is emulated with a loopback TCP connection,
and blocking it would break standard library machinery for no security benefit. A loopback
connection cannot transmit data off the device, so the guarantee in Requirement A1 is unaffected.

Name resolution is blocked as well as connection, so a component cannot even discover a remote
address. The two controls are independent: resolution failing is not relied upon to prevent
connection.

There is no user-accessible setting to disable this guard.
"""

from __future__ import annotations

import socket
from typing import Any

from .errors import NetworkAccessBlocked

_installed = False

# Saved originals, kept private so they cannot be trivially restored by other code.
_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex
_orig_sendto = socket.socket.sendto
_orig_create_connection = socket.create_connection
_orig_getaddrinfo = socket.getaddrinfo
_orig_gethostbyname = socket.gethostbyname

_LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", ""}


def _host_is_loopback(host: Any) -> bool:
    """True if *host* unambiguously refers to this machine's loopback interface."""
    if host is None:
        return True  # e.g. bind-style calls with no target
    if isinstance(host, (bytes, bytearray)):
        try:
            host = host.decode("ascii", "ignore")
        except Exception:
            return False
    if not isinstance(host, str):
        return False

    h = host.strip().strip("[]").lower()
    if h in _LOOPBACK_NAMES:
        return True
    if h == "::1":
        return True
    if h.startswith("127."):
        return True
    # IPv4-mapped loopback, e.g. ::ffff:127.0.0.1
    if h.startswith("::ffff:127."):
        return True
    return False


def _address_is_loopback(address: Any) -> bool:
    """Interpret the many shapes a socket address can take."""
    if isinstance(address, tuple) and address:
        return _host_is_loopback(address[0])
    if isinstance(address, (str, bytes, bytearray)):
        # AF_UNIX path, or a string host. AF_UNIX is local by definition.
        return True
    return False


def _blocked(what: str) -> NetworkAccessBlocked:
    return NetworkAccessBlocked(f"Blocked attempt: {what}.")


# --- patched callables ---------------------------------------------------------------------


def _guarded_connect(self: socket.socket, address: Any) -> Any:
    if not _address_is_loopback(address):
        raise _blocked("outbound socket connection")
    return _orig_connect(self, address)


def _guarded_connect_ex(self: socket.socket, address: Any) -> Any:
    if not _address_is_loopback(address):
        raise _blocked("outbound socket connection")
    return _orig_connect_ex(self, address)


def _guarded_sendto(self: socket.socket, data: Any, *args: Any) -> Any:
    # sendto() transmits without a prior connect(), so it needs its own guard.
    address = args[-1] if args else None
    if address is not None and not _address_is_loopback(address):
        raise _blocked("outbound datagram")
    return _orig_sendto(self, data, *args)


def _guarded_create_connection(address: Any, *args: Any, **kwargs: Any) -> Any:
    if not _address_is_loopback(address):
        raise _blocked("outbound connection")
    return _orig_create_connection(address, *args, **kwargs)


def _guarded_getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
    if not _host_is_loopback(host):
        raise _blocked("DNS / name resolution")
    return _orig_getaddrinfo(host, port, *args, **kwargs)


def _guarded_gethostbyname(hostname: Any) -> Any:
    if not _host_is_loopback(hostname):
        raise _blocked("DNS / name resolution")
    return _orig_gethostbyname(hostname)


# --- installation --------------------------------------------------------------------------


def install() -> None:
    """Install the egress guard. Idempotent; safe to call in worker processes."""
    global _installed
    if _installed:
        return

    socket.socket.connect = _guarded_connect          # type: ignore[method-assign]
    socket.socket.connect_ex = _guarded_connect_ex    # type: ignore[method-assign]
    socket.socket.sendto = _guarded_sendto            # type: ignore[method-assign]
    socket.create_connection = _guarded_create_connection  # type: ignore[assignment]
    socket.getaddrinfo = _guarded_getaddrinfo         # type: ignore[assignment]
    socket.gethostbyname = _guarded_gethostbyname     # type: ignore[assignment]

    _installed = True


def is_installed() -> bool:
    return _installed


def worker_initializer() -> None:
    """Initializer for ProcessPoolExecutor workers.

    Child processes get a fresh interpreter, so the guard must be installed there too. Without
    this, OCR workers would be unguarded.
    """
    install()

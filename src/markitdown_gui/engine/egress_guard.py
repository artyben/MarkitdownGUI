"""Process-wide block on outbound network connections.

The guard replaces the connection and name-resolution entry points of the :mod:`socket` module
so that any attempt to reach an address outside this machine raises
:class:`~markitdown_gui.engine.errors.NetworkAccessBlockedError`.

Scope of the block:

* Refused: connections and datagrams to any non-loopback address, and resolution of any
  non-loopback hostname.
* Permitted: loopback (``127.0.0.0/8``, ``::1``, ``localhost``). A loopback connection cannot
  carry data off the device, so permitting it costs nothing against the guarantee this guard
  exists to make.

  The permission is a precaution rather than a requirement. :func:`socket.socketpair` is
  implemented on Windows over a loopback TCP connection, and standard-library machinery can
  reach for it without the application asking; blocking loopback would risk breaking that for
  no security gain. It was measured: instrumenting :func:`socket.socketpair` and
  :meth:`socket.socket.connect` across bootstrap, a conversion and construction of the
  recogniser recorded no loopback use by any component of this application. The permission is
  therefore held open deliberately, and ``test_loopback_is_permitted`` keeps it explicit rather
  than incidental.

Connection and resolution are blocked independently: the block on connection does not depend on
resolution having failed first.

The guard is installed by :func:`markitdown_gui.engine.bootstrap` before any converter is
constructed, and exposes no means of being disabled.

Verified by ``tests/test_compliance_a1_network.py``.
"""

from __future__ import annotations

import socket
from typing import Any, NoReturn

from .errors import NetworkAccessBlockedError

# Originals captured at import time, before any replacement occurs.
_ORIGINAL_CONNECT = socket.socket.connect
_ORIGINAL_CONNECT_EX = socket.socket.connect_ex
_ORIGINAL_SENDTO = socket.socket.sendto
_ORIGINAL_CREATE_CONNECTION = socket.create_connection
_ORIGINAL_GETADDRINFO = socket.getaddrinfo
_ORIGINAL_GETHOSTBYNAME = socket.gethostbyname

#: Hostnames that resolve to this machine's loopback interface.
_LOOPBACK_NAMES = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", ""})


class _GuardState:
    """Installation state, held on an object so no module-level ``global`` is required."""

    installed: bool = False


_state = _GuardState()


def _host_is_loopback(host: object) -> bool:
    """Return whether *host* refers unambiguously to the loopback interface.

    Args:
        host: Hostname or address in any form a socket call may supply.

    Returns:
        True for loopback names and addresses, and for ``None``, which denotes no target.
    """
    if host is None:
        return True
    if isinstance(host, bytes | bytearray):
        host = host.decode("ascii", "ignore")
    if not isinstance(host, str):
        return False

    name = host.strip().strip("[]").lower()
    return (
        name in _LOOPBACK_NAMES
        or name == "::1"
        or name.startswith("127.")
        or name.startswith("::ffff:127.")
    )


def _address_is_loopback(address: object) -> bool:
    """Return whether a socket address denotes the loopback interface or a local socket.

    Args:
        address: Address in any of the forms accepted by the socket API.

    Returns:
        True for loopback addresses and for AF_UNIX paths, which are local by definition.
    """
    if isinstance(address, tuple) and address:
        return _host_is_loopback(address[0])
    return isinstance(address, str | bytes | bytearray)


def _refuse(operation: str) -> NoReturn:
    """Raise :class:`NetworkAccessBlockedError` for a refused *operation*.

    Raises:
        NetworkAccessBlockedError: Always.
    """
    message = f"Blocked attempt: {operation}."
    raise NetworkAccessBlockedError(message)


def _guarded_connect(self: socket.socket, address: Any) -> None:
    """Replace :meth:`socket.socket.connect`, refusing non-loopback targets."""
    if not _address_is_loopback(address):
        _refuse("outbound socket connection")
    _ORIGINAL_CONNECT(self, address)


def _guarded_connect_ex(self: socket.socket, address: Any) -> int:
    """Replace :meth:`socket.socket.connect_ex`, refusing non-loopback targets."""
    if not _address_is_loopback(address):
        _refuse("outbound socket connection")
    return _ORIGINAL_CONNECT_EX(self, address)


def _guarded_sendto(self: socket.socket, data: Any, *args: Any) -> int:
    """Replace :meth:`socket.socket.sendto`, refusing non-loopback targets.

    Datagrams are sent without a preceding ``connect``, so this path requires its own check.
    """
    address = args[-1] if args else None
    if address is not None and not _address_is_loopback(address):
        _refuse("outbound datagram")
    return _ORIGINAL_SENDTO(self, data, *args)


def _guarded_create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
    """Replace :func:`socket.create_connection`, refusing non-loopback targets."""
    if not _address_is_loopback(address):
        _refuse("outbound connection")
    return _ORIGINAL_CREATE_CONNECTION(address, *args, **kwargs)


def _guarded_getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
    """Replace :func:`socket.getaddrinfo`, refusing non-loopback hostnames."""
    if not _host_is_loopback(host):
        _refuse("DNS / name resolution")
    return _ORIGINAL_GETADDRINFO(host, port, *args, **kwargs)


def _guarded_gethostbyname(hostname: Any) -> str:
    """Replace :func:`socket.gethostbyname`, refusing non-loopback hostnames."""
    if not _host_is_loopback(hostname):
        _refuse("DNS / name resolution")
    return _ORIGINAL_GETHOSTBYNAME(hostname)


def install() -> None:
    """Install the guard. Idempotent, and safe to call in worker processes."""
    if _state.installed:
        return

    socket.socket.connect = _guarded_connect  # type: ignore[method-assign,assignment]
    socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign,assignment]
    socket.socket.sendto = _guarded_sendto  # type: ignore[method-assign,assignment]
    socket.create_connection = _guarded_create_connection
    socket.getaddrinfo = _guarded_getaddrinfo
    socket.gethostbyname = _guarded_gethostbyname

    _state.installed = True


def is_installed() -> bool:
    """Return whether the guard is currently installed in this process."""
    return _state.installed

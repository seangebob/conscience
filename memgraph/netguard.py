"""Enforce "nothing leaves the machine" at runtime.

install() makes any outbound network connection or DNS lookup raise
NetworkBlocked. Local Unix-domain sockets keep working, since the standard
library uses them internally.
"""

import socket

_originals: dict[str, object] = {}


class NetworkBlocked(RuntimeError):
    pass


def _blocked(*args, **kwargs):
    raise NetworkBlocked(f"network access is disabled in memgraph: {args!r}")


def _guarded_connect(self, address):
    if self.family == socket.AF_UNIX:
        return _originals["connect"](self, address)
    _blocked(address)


def _guarded_connect_ex(self, address):
    if self.family == socket.AF_UNIX:
        return _originals["connect_ex"](self, address)
    _blocked(address)


def install() -> None:
    if _originals:
        return
    _originals.update(
        connect=socket.socket.connect,
        connect_ex=socket.socket.connect_ex,
        create_connection=socket.create_connection,
        getaddrinfo=socket.getaddrinfo,
    )
    socket.socket.connect = _guarded_connect
    socket.socket.connect_ex = _guarded_connect_ex
    socket.create_connection = _blocked
    socket.getaddrinfo = _blocked


def uninstall() -> None:
    if not _originals:
        return
    socket.socket.connect = _originals["connect"]
    socket.socket.connect_ex = _originals["connect_ex"]
    socket.create_connection = _originals["create_connection"]
    socket.getaddrinfo = _originals["getaddrinfo"]
    _originals.clear()


def is_installed() -> bool:
    return bool(_originals)

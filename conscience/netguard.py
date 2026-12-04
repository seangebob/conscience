"""Enforce "nothing leaves the machine" at runtime.

install() makes any network traffic to a non-loopback address, and any DNS
lookup of a non-local name, raise NetworkBlocked. Loopback stays open because
the local model server (Ollama, M6) listens on 127.0.0.1, and Unix-domain
sockets stay open because the standard library uses them internally.

This guards Python-level sockets only. Subprocesses and native libraries that
open their own sockets are outside its reach; the wifi-off run (M9) covers those.
"""

import ipaddress
import socket

_originals: dict[str, object] = {}

_LOCAL_NAMES = {"localhost", "localhost.", "ip6-localhost"}


class NetworkBlocked(RuntimeError):
    pass


def _is_local_host(host) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    host = str(host).split("%", 1)[0]  # strip IPv6 zone id
    if host.lower() in _LOCAL_NAMES:
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False  # any other hostname would need a real DNS lookup
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def _check(sock, address) -> None:
    if sock.family == socket.AF_UNIX:
        return
    host = address[0] if isinstance(address, tuple) else address
    if not _is_local_host(host):
        raise NetworkBlocked(f"network access is disabled in conscience: {address!r}")


def _guarded_connect(self, address):
    _check(self, address)
    return _originals["connect"](self, address)


def _guarded_connect_ex(self, address):
    _check(self, address)
    return _originals["connect_ex"](self, address)


def _guarded_sendto(self, data, *args):
    # sendto(data, address) or sendto(data, flags, address)
    _check(self, args[-1])
    return _originals["sendto"](self, data, *args)


def _guarded_sendmsg(self, buffers, *args, **kwargs):
    # sendmsg(buffers[, ancdata[, flags[, address]]])
    address = args[2] if len(args) > 2 else kwargs.get("address")
    if address is not None:
        _check(self, address)
    return _originals["sendmsg"](self, buffers, *args, **kwargs)


def _host_guard(name):
    def guarded(host, *args, **kwargs):
        if not _is_local_host(host):
            raise NetworkBlocked(f"DNS lookup is disabled in conscience: {host!r}")
        return _originals[name](host, *args, **kwargs)
    return guarded


_SOCKET_METHODS = {
    "connect": _guarded_connect,
    "connect_ex": _guarded_connect_ex,
    "sendto": _guarded_sendto,
    "sendmsg": _guarded_sendmsg,
}
_LOOKUPS = ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr")


def install() -> None:
    if _originals:
        return
    for name, guarded in _SOCKET_METHODS.items():
        _originals[name] = getattr(socket.socket, name)
        setattr(socket.socket, name, guarded)
    for name in _LOOKUPS:
        _originals[name] = getattr(socket, name)
        setattr(socket, name, _host_guard(name))


def uninstall() -> None:
    if not _originals:
        return
    for name in _SOCKET_METHODS:
        setattr(socket.socket, name, _originals[name])
    for name in _LOOKUPS:
        setattr(socket, name, _originals[name])
    _originals.clear()


def is_installed() -> bool:
    return bool(_originals)

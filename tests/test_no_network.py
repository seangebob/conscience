import socket
import urllib.request

import pytest

from memgraph import netguard
from memgraph.netguard import NetworkBlocked


def test_guard_is_active_in_tests():
    assert netguard.is_installed()


def test_tcp_connect_blocked():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with pytest.raises(NetworkBlocked):
        s.connect(("127.0.0.1", 80))
    s.close()


def test_connect_ex_blocked():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    with pytest.raises(NetworkBlocked):
        s.connect_ex(("1.1.1.1", 443))
    s.close()


def test_udp_connect_blocked():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    with pytest.raises(NetworkBlocked):
        s.connect(("8.8.8.8", 53))
    s.close()


def test_dns_blocked():
    with pytest.raises(NetworkBlocked):
        socket.getaddrinfo("example.com", 443)


def test_http_blocked():
    with pytest.raises((NetworkBlocked, urllib.error.URLError)) as exc:
        urllib.request.urlopen("https://example.com", timeout=1)
    # urllib may wrap the error; either way the cause must be the guard.
    err = exc.value
    assert isinstance(err, NetworkBlocked) or isinstance(err.reason, NetworkBlocked)


def test_unix_sockets_still_work():
    a, b = socket.socketpair()
    a.sendall(b"ping")
    assert b.recv(4) == b"ping"
    a.close()
    b.close()


def test_uninstall_restores():
    netguard.uninstall()
    try:
        assert socket.getaddrinfo is not None
        assert not netguard.is_installed()
    finally:
        netguard.install()

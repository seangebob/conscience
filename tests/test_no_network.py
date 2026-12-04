import socket
import threading
import urllib.error
import urllib.request

import pytest

from conscience import netguard
from conscience.netguard import NetworkBlocked


def test_guard_is_active_in_tests():
    assert netguard.is_installed()


@pytest.mark.parametrize("host", ["1.1.1.1", "10.0.0.1", "192.168.1.1", "example.com", ""])
def test_tcp_connect_blocked(host):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        with pytest.raises(NetworkBlocked):
            s.connect((host, 443))


def test_ipv6_connect_blocked():
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
        with pytest.raises(NetworkBlocked):
            s.connect(("2606:4700:4700::1111", 443))


def test_ipv4_mapped_ipv6_blocked():
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
        with pytest.raises(NetworkBlocked):
            s.connect(("::ffff:1.1.1.1", 443))


def test_connect_ex_blocked():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        with pytest.raises(NetworkBlocked):
            s.connect_ex(("1.1.1.1", 443))


def test_udp_connect_blocked():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        with pytest.raises(NetworkBlocked):
            s.connect(("8.8.8.8", 53))


def test_udp_sendto_blocked():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        with pytest.raises(NetworkBlocked):
            s.sendto(b"x", ("8.8.8.8", 53))
        with pytest.raises(NetworkBlocked):
            s.sendto(b"x", 0, ("8.8.8.8", 53))


def test_udp_sendmsg_blocked():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        with pytest.raises(NetworkBlocked):
            s.sendmsg([b"x"], [], 0, ("8.8.8.8", 53))


@pytest.mark.parametrize(
    "lookup", ["getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"]
)
def test_dns_blocked(lookup):
    args = ("example.com", 443) if lookup == "getaddrinfo" else ("example.com",)
    with pytest.raises(NetworkBlocked):
        getattr(socket, lookup)(*args)


def test_http_blocked():
    with pytest.raises((NetworkBlocked, urllib.error.URLError)) as exc:
        urllib.request.urlopen("https://example.com", timeout=1)
    # urllib may wrap the error; either way the cause must be the guard.
    err = exc.value
    assert isinstance(err, NetworkBlocked) or isinstance(err.reason, NetworkBlocked)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_loopback_allowed(host):
    """The local model server (Ollama) listens on loopback; it must stay reachable."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        t = threading.Thread(target=lambda: server.accept()[0].sendall(b"ok"))
        t.start()
        with socket.create_connection((host, port), timeout=2) as client:
            assert client.recv(2) == b"ok"
        t.join()


def test_loopback_udp_allowed():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as rx, \
         socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
        rx.bind(("127.0.0.1", 0))
        tx.sendto(b"ping", rx.getsockname())
        assert rx.recv(4) == b"ping"


def test_unix_sockets_still_work():
    a, b = socket.socketpair()
    a.sendall(b"ping")
    assert b.recv(4) == b"ping"
    a.close()
    b.close()


def test_uninstall_restores_and_reinstall_is_idempotent():
    guarded = socket.getaddrinfo
    netguard.uninstall()
    try:
        assert socket.getaddrinfo is not guarded
        assert not netguard.is_installed()
    finally:
        netguard.install()
        netguard.install()
    assert netguard.is_installed()
    with pytest.raises(NetworkBlocked):
        socket.getaddrinfo("example.com", 443)

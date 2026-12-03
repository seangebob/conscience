"""M9: the operating system's view of a run — how scripts/netlog.py reads it."""

import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import netlog  # noqa: E402

HEADER = ("time,,interface,state,bytes_in,bytes_out,rx_dupe,rx_ooo,re-tx,rtt_avg,rcvsize,"
          "tx_win,tc_class,tc_mgt,cc_algo,P,C,R,W,arch,epid,")


def row(label, interface="", state="", bytes_in="", bytes_out="", arch="", epid=""):
    cells = ["10:00:00.0", label, interface, state, bytes_in, bytes_out] + [""] * 13 + [arch, epid, ""]
    return ",".join(cells)


def log(*rows):
    return "\n".join([HEADER, *rows]) + "\n"


def test_a_connection_belongs_to_the_process_row_above_it():
    found = netlog.parse(log(
        row("Python.100", bytes_in="0"),
        row("tcp4 127.0.0.1:5000<->127.0.0.1:11434", "lo0", "Established", "10", "20", "so"),
        row("Code Helper (Plugin).200"),
        row("tcp4 10.0.0.2:6000<->20.1.2.3:443", "en0", "Established", "1", "2", "ch")))
    assert [(s.pid, s.process, s.remote, s.kind) for s in found] == [
        (100, "Python", "127.0.0.1:11434", "socket"), (200, "Code Helper (Plugin)", "20.1.2.3:443", "channel")]
    assert (found[0].bytes_in, found[0].bytes_out) == (10, 20)


def test_a_header_or_an_unreadable_row_ends_the_process_above():
    found = netlog.parse(log(
        row("Python.100"),
        HEADER,                                                    # a new sample
        row("tcp4 10.0.0.2:6000<->20.1.2.3:443", "en0", arch="ch"),
        row("Python.100"),
        "garbage",                                                 # a cut-off row
        row("tcp4 10.0.0.2:6001<->20.1.2.4:443", "en0", arch="ch")))
    assert found == []


def test_each_connection_goes_to_the_process_listing_it_most():
    conn = "tcp4 10.0.0.2:6000<->20.1.2.3:443"
    found = netlog.parse(log(row("Code Helper.200"), row(conn, "en0"), row("Code Helper.200"),
                             row(conn, "en0"), row("Python.100"), row(conn, "en0"),
                             row("Python.100"), row("tcp4 127.0.0.1:1<->*:*", "lo0"),
                             row("ollama.300"), row("tcp4 127.0.0.1:1<->*:*", "lo0")))
    assert {(s.pid, s.remote) for s in found} == {(200, "20.1.2.3:443"), (100, "*:*"),
                                                  (300, "*:*")}


def test_quic_and_the_on_behalf_of_process_are_read():
    found = netlog.parse(log(row("trustd.50"),
                             row("quic6 fe80::1.443<->2607:f8b0::1.443", "en0", arch="ch", epid="100"),
                             row("Python.100"),
                             row("tcp4 127.0.0.1:5<->127.0.0.1:11434", "lo0", epid="100")))
    assert [(s.pid, s.proto, s.epid) for s in found] == [(50, "quic6", 100), (100, "tcp4", None)]


@pytest.mark.parametrize("endpoint, proto, expected", [
    ("127.0.0.1:11434", "tcp4", ("127.0.0.1", "11434")),
    ("::1.11434", "tcp6", ("::1", "11434")),
    ("[::1]:11434", "tcp4", ("::1", "11434")),
    ("*:*", "tcp4", ("*", "*")),
])
def test_endpoints_split_in_either_tool_s_spelling(endpoint, proto, expected):
    assert netlog.split_endpoint(endpoint, proto) == expected


@pytest.mark.parametrize("host, interface, local", [
    ("127.0.0.1", "", True), ("::1", "", True), ("*", "", True), ("fe80::1", "", False),
    ("10.0.0.2", "lo0", True), ("192.0.2.1", "en0", False), ("20.184.175.13", "", False),
    ("2607:f8b0::1", "", False), ("fe80::2%en0", "", False), ("fe80::1", "lo0", True),
    ("fe80::1%lo0", "", True), ("FE80::1%LO0", "", True),
])
def test_local_means_this_machine(host, interface, local):
    assert netlog.is_local(host, interface) is local


def watch(pids=(100,), model=(300,), held=()):
    return netlog.Watch(root=pids[0], pids=set(pids), model=set(model), held=set(held))


def sock(pid, remote, *, epid=None, kind="socket", interface="en0"):
    return netlog.Socket(pid, f"p{pid}", "tcp4", "10.0.0.2:1", remote, interface, "Established",
                         0, 0, kind, epid)


def test_only_the_run_s_connections_are_kept():
    found = [sock(100, "127.0.0.1:11434", interface="lo0"), sock(200, "20.1.2.3:443"),
             sock(300, "127.0.0.1:9", interface="lo0"), sock(50, "20.1.2.4:443", epid=100),
             sock(51, "20.1.2.5:443", epid=999), sock(400, "192.0.2.1:9")]
    assert [s.pid for s in netlog.kept(found, watch())] == [100, 300, 50]
    assert [s.pid for s in netlog.kept(found, watch(), control=400)] == [100, 300, 50, 400]


def test_an_outside_channel_or_one_made_on_the_run_s_behalf_fails_it():
    for bad in (sock(100, "20.1.2.3:443", kind="channel"), sock(50, "20.1.2.3:443", epid=100),
                sock(300, "20.1.2.3:443")):
        s = netlog.summarize([sock(100, "127.0.0.1:11434", interface="lo0"), bad], watch())
        assert len(s["outside"]) == 1 and netlog.failed(s)
        assert "FAIL" in netlog.format_summary(s, ["x"])
    assert "on behalf of 100" in netlog.summarize([sock(50, "20.1.2.3:443", epid=100)],
                                                 watch())["outside"][0]


def test_a_socket_lsof_saw_held_fails_the_run_even_if_nettop_missed_it():
    s = netlog.summarize([], watch(held={(100, "Python", "10.0.0.2:5->20.1.2.3:443"),
                                         (100, "Python", "127.0.0.1:5->127.0.0.1:11434"),
                                         (300, "ollama", "127.0.0.1:11434")}))
    assert s["held_outside"] == ["Python.100 10.0.0.2:5->20.1.2.3:443"] and netlog.failed(s)


def test_a_clean_run_passes_and_counts_its_model_connections():
    to_model = [netlog.Socket(100, "Python", "tcp4", f"127.0.0.1:{port}", "127.0.0.1:11434",
                              "lo0", "Established", 0, 0) for port in (5, 6)]
    s = netlog.summarize(to_model, watch())
    assert s["model_connections"] == 2 and not netlog.failed(s)
    assert "PASS" in netlog.format_summary(s, ["x"])


def test_the_control_must_be_caught_or_the_log_cannot_vouch():
    clean = [sock(100, "127.0.0.1:11434", interface="lo0")]
    caught = netlog.summarize(clean + [sock(400, "192.0.2.1:9")], watch(), control=400)
    assert caught["control"] is True and not netlog.failed(caught)
    assert caught["outside"] == []                          # the control is not the run's
    missed = netlog.summarize(clean, watch(), control=400)
    assert missed["control"] is False and netlog.failed(missed)
    assert "INCONCLUSIVE" in netlog.format_summary(missed, ["x"])


def test_descendants_follow_the_whole_tree_and_nothing_else():
    table = [(1, 0, "launchd"), (10, 1, "uv"), (11, 10, "python"), (12, 11, "python"),
             (13, 12, "nc"), (20, 1, "Code Helper")]
    assert set(netlog.descendants(table, 10)) == {10, 11, 12, 13}
    assert netlog.descendants(table, 99) == {}


def test_lsof_lines_are_read_by_pid_and_connection():
    lines = ["Python  100 me  3u IPv4 0x1 0t0 TCP 127.0.0.1:5->127.0.0.1:11434 (ESTABLISHED)",
             "ollama  300 me  9u IPv4 0x2 0t0 TCP 127.0.0.1:11434 (LISTEN)", "short line"]
    assert netlog.parse_lsof(lines) == {(100, "Python", "127.0.0.1:5->127.0.0.1:11434"),
                                       (300, "ollama", "127.0.0.1:11434")}


def test_a_failing_command_s_exit_code_is_returned(tmp_path, monkeypatch):
    from tests.test_netlog_capture_health import _healthy
    monkeypatch.setattr(netlog, "NETTOP", [sys.executable, "-c", _healthy()])
    monkeypatch.setattr(netlog, "STARTUP", 0.4)
    monkeypatch.setattr(netlog, "SETTLE", 0.4)
    out = io.StringIO()
    code = netlog.main(["--out", str(tmp_path), "--", sys.executable, "-c", "raise SystemExit(3)"],
                       out=out)
    assert code == 3 and "capture                 usable" in out.getvalue() and (tmp_path / "summary.txt").exists()
    assert not (tmp_path / ".nettop.csv").exists()          # other apps' rows are never kept


def test_a_control_seen_only_on_this_machine_was_not_caught():
    s = netlog.summarize([sock(400, "127.0.0.1:9", interface="lo0")], watch(), control=400)
    assert s["control"] is False and netlog.failed(s)


def test_a_nettop_connection_to_an_ipv6_link_local_peer_is_outside():
    found = netlog.parse(log(row("Python.100"),
                             row("tcp6 fe80::1.50000<->fe80::2.443", "en0")))
    assert len(found) == 1
    assert netlog.outside(found[0])


def test_an_lsof_connection_to_an_ipv6_link_local_peer_is_outside():
    held = {(100, "Python", "[fe80::1%en0]:50000->[fe80::2%en0]:443")}
    assert netlog.held_outside(held)


def test_link_local_over_loopback_is_still_this_mac():
    """macOS gives lo0 its own link-local address, fe80::1%lo0: a connection to
    it never leaves the machine, in either tool's view."""
    found = netlog.parse(log(row("Python.100"),
                             row("tcp6 fe80::1%lo0.50000<->fe80::1%lo0.11434", "lo0")))
    assert len(found) == 1 and not netlog.outside(found[0])
    assert not netlog.held_outside({(100, "Python", "[fe80::1%lo0]:50000->[fe80::1%lo0]:11434")})


@pytest.mark.parametrize("connection, away", [
    # lsof drops the %lo0 zone: a loopback link-local connection runs from
    # lo0's own address to itself, spelled bare or with the interface index
    # embedded (fe80:1::, as this Mac's lsof writes it)
    ("[fe80::1]:50000->[fe80::1]:11434", False),
    ("[fe80:1::1]:50050->[fe80:1::1]:50049", False),
    # a peer on the network has an address of its own, also without a zone
    ("[fe80::abcd]:50000->[fe80::1]:443", True),
    ("[fe80:4::abcd]:50000->[fe80:4::1]:443", True),
    ("[fe80::1]:50000->[fe80::2]:443", True),
])
def test_a_scope_less_link_local_connection_is_judged_by_its_own_address(connection, away):
    assert bool(netlog.held_outside({(100, "Python", connection)})) is away

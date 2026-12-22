"""The OS probers, end to end, with commands answered from fixtures and HTTP/DNS mocked.

The safety test at the bottom records every destination the probes contact and checks it against the
allow-list (config/endpoints.yaml + the gateway + the named site).
"""

from __future__ import annotations

import email.utils
import json
import socket
import ssl
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import dns.message
import dns.query
import httpx
import pytest

from diagnose.config import load_endpoints
from diagnose.probes import get_prober, linux, macos, system, windows
from diagnose.probes.base import ProbeContext
from diagnose.probes.netguard import CommandResult

FIX = Path(__file__).parent / "fixtures"


def fx(path: str) -> str:
    return (FIX / path).read_bytes().decode("utf-8")


class Commands:
    """Answers run_command calls from a table of {first words: (stdout, returncode)}."""

    def __init__(
        self, table: dict[tuple[str, ...], tuple[str, int] | Callable[[list[str]], tuple[str, int]]]
    ):
        self.table = table
        self.calls: list[list[str]] = []

    def __call__(self, argv, timeout: float = 10.0) -> CommandResult:
        argv = list(argv)
        self.calls.append(argv)
        for key in sorted(self.table, key=len, reverse=True):
            if tuple(argv[: len(key)]) == key:
                entry = self.table[key]
                out, rc = entry(argv) if callable(entry) else entry
                return CommandResult(tuple(argv), rc, out, "")
        return CommandResult(tuple(argv), None, "", "not found", missing=True)


class Net:
    """Mock HTTP and DNS. Records every destination."""

    def __init__(self) -> None:
        self.hosts: list[str] = []
        self.http_handler: Callable[[httpx.Request], httpx.Response] = self.healthy
        self.dns_fail = False
        self.direct_fail = False
        self.date_offset = 0.0

    def healthy(self, request: httpx.Request) -> httpx.Response:
        date = email.utils.formatdate(time.time() + self.date_offset, usegmt=True)
        if request.url.path == "/generate_204":
            return httpx.Response(204, headers={"Date": date})
        if request.url.path == "/connecttest.txt":
            return httpx.Response(200, text="Microsoft Connect Test", headers={"Date": date})
        return httpx.Response(200, text="<html>ok</html>", headers={"Date": date})

    def client(self, endpoints, timeout):
        def handler(request: httpx.Request) -> httpx.Response:
            self.hosts.append(request.url.host)
            return self.http_handler(request)

        return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)

    def getaddrinfo(self, name, port, *args, **kwargs):
        self.hosts.append(name)
        if self.dns_fail:
            raise socket.gaierror(-2, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("198.51.100.7", port))]

    def udp(self, query, where, timeout=None, **kwargs):
        self.hosts.append(where)
        if self.direct_fail:
            raise dns.exception.Timeout()
        return dns.message.make_response(query)


@pytest.fixture
def net(monkeypatch) -> Net:
    n = Net()
    monkeypatch.setattr(system, "http_client", n.client)
    monkeypatch.setattr(socket, "getaddrinfo", n.getaddrinfo)
    monkeypatch.setattr(dns.query, "udp", n.udp)
    for var in system.PROXY_VARS:
        monkeypatch.delenv(var, raising=False)
    return n


def ctx(target: str | None = None) -> ProbeContext:
    return ProbeContext(endpoints=load_endpoints(), target=target, allow_slow=True, timeout_s=2.0)


def run_all(prober, context: ProbeContext) -> dict[str, Any]:
    from diagnose.knowledge import load_knowledge

    kb = load_knowledge()
    return {t: prober.run(t, context) for t in kb.test_ids}


def ping_answer(fixture: str) -> Callable[[list[str]], tuple[str, int]]:
    return lambda argv: (fx(fixture), 0)


def windows_ping(argv: list[str]) -> tuple[str, int]:
    """Synthesise Windows ping output with as many replies as `-n` asked for."""
    n = int(argv[argv.index("-n") + 1])
    host = argv[-1]
    lines = [f"Pinging {host} with 32 bytes of data:"]
    lines += [f"Reply from {host}: bytes=32 time=12ms TTL=57" for _ in range(n)]
    lines += [
        "",
        f"Ping statistics for {host}:",
        f"    Packets: Sent = {n}, Received = {n}, Lost = 0 (0% loss),",
    ]
    return "\n".join(lines), 0


# ---- Linux -------------------------------------------------------------------------------------------------
@pytest.fixture
def linux_prober(monkeypatch):
    def make(
        table_overrides: dict | None = None, wireless_text: str = "", resolv: str = "resolv_conf_plain.txt"
    ):
        table = {
            ("ip", "-j", "-4", "addr"): (fx("linux/ip_addr_laptop_dhcp.json"), 0),
            ("ip", "-j", "-4", "route"): (
                json.dumps([{"dst": "default", "gateway": "192.168.1.1", "dev": "wlp2s0"}]),
                0,
            ),
            ("iw", "dev"): (fx("linux/iw_link_connected.txt"), 0),
            ("ping",): ping_answer("linux/ping_ok_loopback.txt"),
            ("traceroute",): (fx("linux/traceroute_reached.txt"), 0),
        }
        table.update(table_overrides or {})
        cmds = Commands(table)
        monkeypatch.setattr(linux, "run_command", cmds)
        monkeypatch.setattr(linux, "read_sysfs", lambda root=None: json.loads(fx("linux/sysfs_laptop.json")))
        files = {
            "/etc/resolv.conf": fx(f"linux/{resolv}"),
            "/proc/net/wireless": wireless_text,
            "/proc/net/route": "",
        }
        monkeypatch.setattr(linux, "_read", lambda p: files.get(p, ""))
        return linux.LinuxProber(), cmds

    return make


def test_linux_healthy(linux_prober, net):
    prober, _ = linux_prober()
    res = run_all(prober, ctx("shop.example"))
    outcomes = {t: r.outcome for t, r in res.items()}
    assert outcomes == {
        "link_status": "up",
        "wifi_signal": "strong",
        "ip_config": "dhcp_ok",
        "subnet_sanity": "ok",
        "ping_gateway": "ok",
        "ping_public_ip": "ok",
        "dns_system": "ok",
        "dns_direct": "ok",
        "captive_check": "clean",
        "https_check": "ok",
        "clock_check": "ok",
        "proxy_check": "vpn_active",  # the fixture's wg0 is up
        "loss_latency": "good",
        "traceroute_locate": "beyond",
        "target_site": "ok",
    }
    assert all(r.error is None for r in res.values())
    assert "Home-5G" in res["wifi_signal"].summary
    info = prober.platform_info()
    assert info["os_family"] == "linux" and info["default_gateway"] == "192.168.1.1"
    assert info["dns_servers"] == ["192.168.1.1", "1.1.1.1"]


def test_linux_failures(linux_prober, net, monkeypatch):
    prober, _ = linux_prober(
        {
            ("ip", "-j", "-4", "route"): ("[]", 0),
            ("ping",): ping_answer("linux/ping_timeout.txt"),
            ("iw", "dev"): ("Not connected.", 0),
        }
    )
    net.dns_fail = net.direct_fail = True

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    net.http_handler = broken
    c = ctx()
    assert prober.run("ping_gateway", c).outcome == "fail"  # no default route at all
    assert prober.run("ip_config", c).outcome == "dhcp_ok"
    assert prober.run("subnet_sanity", c).outcome == "inconclusive"
    assert prober.run("wifi_signal", c).outcome == "disconnected"
    assert prober.run("ping_public_ip", c).outcome == "fail"
    assert prober.run("loss_latency", c).outcome == "inconclusive"
    assert prober.run("dns_system", c).outcome == "fail"
    assert prober.run("dns_direct", c).outcome == "fail"
    assert prober.run("captive_check", c).outcome == "fail"
    assert prober.run("https_check", c).outcome == "fail"
    assert prober.run("clock_check", c).outcome == "inconclusive"
    assert prober.run("target_site", c).outcome == "not_applicable"
    monkeypatch.setenv("HTTPS_PROXY", "http://alice:s3cret@10.0.0.9:3128")
    proxy = prober.run("proxy_check", c)
    assert proxy.outcome == "proxy_set"
    assert "s3cret" not in json.dumps(proxy.raw) and "***@10.0.0.9:3128" in json.dumps(proxy.raw)


def test_linux_missing_tools_are_inconclusive(linux_prober, net):
    prober_missing, _ = linux_prober({})
    # Remove ping and traceroute entirely.
    prober_missing._state = None
    linux.run_command.table.pop(("ping",))  # type: ignore[attr-defined]
    linux.run_command.table.pop(("traceroute",))  # type: ignore[attr-defined]
    c = ctx()
    assert prober_missing.run("ping_public_ip", c).outcome == "inconclusive"
    assert prober_missing.run("traceroute_locate", c).outcome == "inconclusive"
    assert prober_missing.run("no_such_test", c).outcome == "inconclusive"


def test_linux_fallbacks(linux_prober, net, monkeypatch):
    # No iproute2: /proc/net/route and psutil are used instead.
    prober, _ = linux_prober({("ip", "-j", "-4", "addr"): ("", 1), ("ip", "-j", "-4", "route"): ("", 1)})
    monkeypatch.setattr(
        linux, "_read", lambda p: fx("linux/proc_net_route_container.txt") if p == "/proc/net/route" else ""
    )
    route = prober.read_route()
    assert route is not None and route.gateway == "192.0.2.1"
    assert prober.read_adapters() is not None
    # systemd-resolved stub → resolvectl
    prober2, _ = linux_prober(
        {("resolvectl", "dns"): (fx("linux/resolvectl_dns.txt"), 0)}, resolv="resolv_conf_stub.txt"
    )
    assert prober2.read_dns_servers(None)[0] == "192.168.1.1"
    # iw missing → /proc/net/wireless
    prober3, _ = linux_prober({("iw", "dev"): ("", 1)}, wireless_text=fx("linux/proc_net_wireless.txt"))
    adapters = prober3.read_adapters()
    w = prober3.read_wifi(adapters or [])
    assert w is not None and w.rssi_dbm == -72
    # gsettings manual proxy
    prober4, _ = linux_prober(
        {
            ("gsettings", "get", "org.gnome.system.proxy", "mode"): ("'manual'", 0),
            ("gsettings", "get", "org.gnome.system.proxy.http", "host"): ("'proxy.lan'", 0),
            ("gsettings", "get", "org.gnome.system.proxy.http", "port"): ("3128", 0),
        }
    )
    p = prober4.read_os_proxy()
    assert p is not None and p.http == "proxy.lan:3128"


def test_http_edge_outcomes(linux_prober, net):
    prober, _ = linux_prober()
    c = ctx("shop.example")

    def portal(request: httpx.Request) -> httpx.Response:
        if request.url.scheme == "http":
            return httpx.Response(302, headers={"Location": "http://login.hotel.example/portal"})
        exc = httpx.ConnectError("tls", request=request)
        cert = ssl.SSLCertVerificationError(1, "verify failed")
        cert.verify_message = "self-signed certificate in certificate chain"
        exc.__cause__ = cert
        raise exc

    net.http_handler = portal
    cap = prober.run("captive_check", c)
    assert cap.outcome == "redirected" and "login.hotel.example" in cap.summary
    https = prober.run("https_check", c)
    assert https.outcome == "tls_error" and "self-signed" in https.summary
    assert prober.run("target_site", c).outcome == "fail"
    assert prober.run("clock_check", c).outcome == "inconclusive"  # 302 without a Date header

    net.http_handler = net.healthy
    net.date_offset = -2 * 86400
    skew = prober.run("clock_check", c)
    assert skew.outcome == "skewed" and "2.0 days ahead" in skew.summary

    net.http_handler = lambda r: httpx.Response(503, headers={"Date": email.utils.formatdate(usegmt=True)})
    assert prober.run("target_site", c).outcome == "fail"
    net.http_handler = lambda r: httpx.Response(200, text="<html>login</html>")
    assert (
        prober.run("captive_check", c).outcome == "redirected"
    )  # 200 with the wrong content is a portal too


# ---- Windows ---------------------------------------------------------------------------------------------
def test_windows_snapshot_path(monkeypatch, net):
    cmds = Commands(
        {
            ("powershell",): (fx("windows/ps_snapshot_wifi_dhcp.json"), 0),
            ("netsh", "wlan"): (fx("windows/netsh_wlan_connected_en.txt"), 0),
            ("ping",): windows_ping,
            ("reg", "query"): (fx("windows/reg_proxy_disabled_pac.txt"), 0),
            ("tracert",): (fx("windows/tracert_isp_stop_en.txt"), 0),
        }
    )
    monkeypatch.setattr(windows, "run_command", cmds)
    p = windows.WindowsProber()
    c = ctx()
    assert p.run("link_status", c).outcome == "up"
    assert p.run("wifi_signal", c).outcome == "strong"
    assert p.run("ip_config", c).outcome == "dhcp_ok"
    assert p.run("ping_gateway", c).outcome == "ok"
    assert p.run("proxy_check", c).outcome == "proxy_set"  # PAC script
    assert p.run("traceroute_locate", c).outcome == "isp"
    loss = p.run("loss_latency", c)
    assert loss.outcome == "good" and loss.raw["sent"] == 20  # four parallel runs of five, merged
    assert p.platform_info()["dns_servers"] == ["192.168.1.1"]


def test_windows_fallback_to_ipconfig(monkeypatch, net):
    cmds = Commands(
        {
            ("powershell",): (fx("windows/ps_error.txt"), 1),
            ("ipconfig", "/all"): (fx("windows/ipconfig_all_en.txt"), 0),
            ("route", "print"): (fx("windows/route_print_en.txt"), 0),
            ("netsh", "wlan"): (fx("windows/netsh_wlan_location_denied.txt"), 1),
            ("reg", "query"): (fx("windows/reg_proxy_enabled.txt"), 0),
            ("netsh", "winhttp"): (fx("windows/netsh_winhttp_direct_en.txt"), 0),
            ("ping",): ping_answer("windows/ping_unreachable_en.txt"),
        }
    )
    monkeypatch.setattr(windows, "run_command", cmds)
    p = windows.WindowsProber()
    c = ctx()
    assert p.run("ip_config", c).outcome == "dhcp_ok"
    assert p.run("subnet_sanity", c).outcome == "ok"
    assert p.run("wifi_signal", c).outcome == "inconclusive"  # Location permission denied
    assert p.run("ping_public_ip", c).outcome == "fail"  # "Destination host unreachable" is not a reply
    assert p.run("proxy_check", c).outcome == "proxy_set"
    assert p.read_dns_servers("Wi-Fi") == ["192.168.1.1", "1.1.1.1"]


def test_windows_winhttp_proxy(monkeypatch):
    cmds = Commands(
        {
            ("reg", "query"): ("", 1),
            ("netsh", "winhttp"): (fx("windows/netsh_winhttp_proxy_en.txt"), 0),
        }
    )
    monkeypatch.setattr(windows, "run_command", cmds)
    proxy = windows.WindowsProber().read_os_proxy()
    assert proxy is not None and proxy.source == "winhttp" and proxy.http == "proxy.corp.example:8080"


# ---- macOS ----------------------------------------------------------------------------------------------
def test_macos_prober(monkeypatch, net):
    cmds = Commands(
        {
            ("networksetup", "-listallhardwareports"): (fx("macos/hardware_ports.txt"), 0),
            ("networksetup", "-getinfo"): (fx("macos/networksetup_getinfo_dhcp.txt"), 0),
            ("ifconfig",): (fx("macos/ifconfig_wifi.txt"), 0),
            ("route", "-n", "get"): (fx("macos/route_get_default.txt"), 0),
            ("system_profiler",): (fx("macos/airport_connected.json"), 0),
            ("scutil", "--proxy"): (fx("macos/scutil_proxy_off.txt"), 0),
            ("scutil", "--dns"): (fx("macos/scutil_dns.txt"), 0),
            ("ping",): ping_answer("macos/ping_ok.txt"),
            ("traceroute",): (fx("linux/traceroute_isp_stop.txt"), 0),
        }
    )
    monkeypatch.setattr(macos, "run_command", cmds)
    p = macos.MacProber()
    c = ctx()
    assert p.run("ip_config", c).outcome == "dhcp_ok"
    assert p.run("wifi_signal", c).outcome == "weak"  # -74 dBm: marginal, not yet very weak
    assert p.run("link_status", c).outcome == "up"
    assert p.run("proxy_check", c).outcome == "vpn_active"  # utun3 is up
    assert p.run("ping_gateway", c).outcome == "ok"
    assert p.run("traceroute_locate", c).outcome == "isp"
    info = p.platform_info()
    assert info["os_family"] == "macos" and info["dns_servers"] == ["192.168.0.1", "1.1.1.1"]


def test_get_prober_by_platform():
    assert get_prober("win32").os_family == "windows"
    assert get_prober("darwin").os_family == "macos"
    assert get_prober("linux").os_family == "linux"


# ---- safety: every destination is on the allow-list -------------------------------------------------------
def test_probes_only_contact_allowed_endpoints(linux_prober, net):
    prober, cmds = linux_prober()
    c = ctx("shop.example")
    run_all(prober, c)
    allowed = set(load_endpoints().allowed_hosts()) | {"shop.example", "192.168.1.1"}
    command_hosts = [argv[-1] for argv in cmds.calls if argv[0] in ("ping", "traceroute")]
    contacted = set(net.hosts) | set(command_hosts)
    assert contacted, "the test should have recorded some traffic"
    assert contacted <= allowed, f"unexpected destinations: {contacted - allowed}"


def test_read_sysfs_from_a_directory_tree(tmp_path):
    eth = tmp_path / "eth0"
    eth.mkdir()
    (eth / "operstate").write_text("up\n", encoding="utf-8")
    (eth / "carrier").write_text("1\n", encoding="utf-8")
    (eth / "type").write_text("1\n", encoding="utf-8")
    wl = tmp_path / "wlan0"
    (wl / "wireless").mkdir(parents=True)
    (wl / "operstate").write_text("dormant\n", encoding="utf-8")
    snap = linux.read_sysfs(tmp_path)
    assert snap["eth0"]["operstate"] == "up" and snap["eth0"]["wireless"] is False
    assert snap["wlan0"]["wireless"] is True and "carrier" not in snap["wlan0"]
    assert linux.read_sysfs(tmp_path / "missing") == {}


def test_healthy_laptop_on_a_full_tunnel_vpn_is_not_blamed_on_the_lan(monkeypatch, net):
    """The default route points at the tunnel; the LAN tests must read the Wi-Fi underneath, not the tunnel."""
    snap = json.loads(fx("windows/ps_snapshot_wifi_dhcp.json"))
    snap["adapters"].append(
        {"Name": "WorkVPN", "InterfaceDescription": "WireGuard Tunnel", "Status": "Up", "ifIndex": 60}
    )
    snap["addresses"].append(
        {
            "InterfaceIndex": 60,
            "IPAddress": "10.8.0.2",
            "PrefixLength": 32,
            "PrefixOrigin": 1,
            "AddressState": 4,
        }
    )
    snap["routes"] = [
        {"InterfaceAlias": "WorkVPN", "InterfaceIndex": 60, "NextHop": "0.0.0.0", "RouteMetric": 0}
    ]
    cmds = Commands(
        {
            ("powershell",): (json.dumps(snap), 0),
            ("netsh", "wlan"): (fx("windows/netsh_wlan_connected_en.txt"), 0),
            ("ping",): windows_ping,
        }
    )
    monkeypatch.setattr(windows, "run_command", cmds)
    p, c = windows.WindowsProber(), ctx()
    got = {
        t: p.run(t, c).outcome
        for t in ("link_status", "ip_config", "subnet_sanity", "wifi_signal", "ping_gateway")
    }
    assert got == {
        "link_status": "up",
        "ip_config": "dhcp_ok",
        "subnet_sanity": "inconclusive",
        "wifi_signal": "strong",
        "ping_gateway": "inconclusive",
    }
    assert p.run("proxy_check", c).outcome == "vpn_active"  # the tunnel itself is still reported


def test_linux_ping_sends_exactly_the_requested_packets(linux_prober):
    prober, cmds = linux_prober()
    prober.ping("1.1.1.1", 3, 1.0)
    argv = cmds.calls[-1]
    assert argv[argv.index("-c") + 1] == "3"
    assert "-w" not in argv  # a deadline makes iputils send until it has 3 replies: 10 packets on a dead path


def test_linux_wifi_level_is_the_median_of_several_readings(linux_prober, net, monkeypatch):
    """One instant reading near -70 dBm flips between strong and weak from run to run."""
    monkeypatch.setattr(linux, "WIFI_SAMPLE_GAP_S", 0.0)
    levels = iter([-68, -73, -72, -69, -74])
    link = fx("linux/iw_link_connected.txt")
    prober, _ = linux_prober(
        {("iw", "dev"): lambda argv: (link.replace("-58 dBm", f"{next(levels)} dBm"), 0)}
    )
    res = prober.run("wifi_signal", ctx())
    assert res.outcome == "weak"  # the first reading alone would have said "strong"
    assert res.raw["rssi_dbm"] == -72
    assert "-72 dBm, varying from -74 to -68 (weak)" in res.summary

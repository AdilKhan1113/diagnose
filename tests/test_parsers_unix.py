"""Linux and macOS parsers against fixtures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from diagnose.probes.parsers import linux as L
from diagnose.probes.parsers import macos as M
from diagnose.probes.parsers.classify import classify_ip, classify_link, classify_quality, classify_trace
from diagnose.probes.parsers.ping import parse_ping_unix

FIX = Path(__file__).parent / "fixtures"


def lx(name: str) -> str:
    return (FIX / "linux" / name).read_text(encoding="utf-8")


def mx(name: str) -> str:
    return (FIX / "macos" / name).read_text(encoding="utf-8")


# ---- Linux: captured container output --------------------------------------------------------------------------
def test_captured_container_files():
    addrs = L.parse_ip_addr_json(lx("ip_addr_container.json"))
    assert addrs["eth0"][0].ip == "192.0.2.2" and addrs["eth0"][0].origin == "static"
    route = L.parse_ip_route_json(lx("ip_route_default_container.json"))
    assert route is not None and route.gateway == "192.0.2.1" and route.interface == "eth0"
    proc = L.parse_proc_net_route(lx("proc_net_route_container.txt"))
    assert proc is not None and proc.gateway == "192.0.2.1"
    ping = parse_ping_unix(lx("ping_ok_loopback.txt"))
    assert ping is not None and ping.sent == ping.received == 3


# ---- Linux: addresses and routes -----------------------------------------------------------------------------------
def test_ip_addr_dynamic_flag_means_dhcp():
    addrs = L.parse_ip_addr_json(lx("ip_addr_laptop_dhcp.json"))
    assert addrs["wlp2s0"][0].origin == "dhcp"
    assert addrs["docker0"][0].origin == "static"
    assert L.parse_ip_addr_json(lx("ip_addr_apipa.json"))["enp0s31f6"][0].origin == "apipa"
    assert L.parse_ip_addr_json("not json") == {}
    assert L.parse_ip_addr_json('{"not": "a list"}') == {}


def test_ip_route_lowest_metric_and_onlink():
    route = L.parse_ip_route_json(lx("ip_route_multi.json"))
    assert route is not None and route.interface == "enp0s31f6" and route.gateway == "10.0.0.1"
    vpn = L.parse_ip_route_json(lx("ip_route_vpn_onlink.json"))
    assert vpn is not None and vpn.interface == "wg0" and vpn.gateway is None
    assert L.parse_ip_route_json(lx("ip_route_empty.json")) is None
    assert L.parse_ip_route_json("{oops") is None


def test_proc_net_route_two_defaults():
    route = L.parse_proc_net_route(lx("proc_net_route_two_defaults.txt"))
    assert route is not None and route.gateway == "10.0.0.1" and route.metric == 100
    assert L.parse_proc_net_route("Iface\tDestination\n") is None


def test_sysfs_kinds_and_links():
    snap = L.parse_sysfs_snapshot(json.loads(lx("sysfs_laptop.json")))
    kinds = {k: v[0] for k, v in snap.items()}
    assert kinds == {
        "lo": "loopback",
        "enp0s31f6": "ethernet",
        "wlp2s0": "wifi",
        "docker0": "virtual",
        "veth1a2b3c": "virtual",
        "wg0": "vpn",
        "tun0": "vpn",
    }
    assert snap["wlp2s0"][1] and not snap["enp0s31f6"][1]
    assert snap["wg0"][1]  # operstate unknown + carrier 1
    assert not snap["tun0"][1]  # unknown without carrier
    adapters = L.build_adapters(snap, L.parse_ip_addr_json(lx("ip_addr_laptop_dhcp.json")))
    assert classify_link(adapters) == "up"  # the veth/docker/vpn interfaces don't count, wlp2s0 does


def test_resolvers():
    assert L.parse_resolv_conf(lx("resolv_conf_plain.txt")) == ["192.168.1.1", "1.1.1.1"]
    assert L.parse_resolv_conf(lx("resolv_conf_stub.txt")) == ["127.0.0.53"]
    assert L.parse_resolvectl_dns(lx("resolvectl_dns.txt")) == ["192.168.1.1", "fd00::1", "10.64.0.1"]


# ---- Linux: Wi-Fi ---------------------------------------------------------------------------------------------------
def test_proc_net_wireless():
    assert L.parse_proc_net_wireless(lx("proc_net_wireless.txt")) == {"wlp2s0": (38.0, -72.0)}
    assert L.parse_proc_net_wireless(lx("proc_net_wireless_unsigned.txt")) == {"wlan0": (60.0, -61.0)}


def test_iw_link():
    w = L.parse_iw_link(lx("iw_link_connected.txt"), "wlp2s0")
    assert w is not None and w.connected and w.ssid == "Home-5G" and w.rssi_dbm == -58
    assert w.bssid == "a4:2b:8c:11:3e:90" and w.channel == "5180.0 MHz"
    off = L.parse_iw_link(lx("iw_link_not_connected.txt"), "wlp2s0")
    assert off is not None and not off.connected
    assert L.parse_iw_link("") is None
    assert L.parse_iw_link("command failed: No such device (-19)") is None


def test_nmcli_wifi_escaping():
    w = L.parse_nmcli_wifi(lx("nmcli_wifi.txt"))
    assert w is not None and w.connected and w.ssid == "Home-5G" and w.signal_percent == 44
    assert w.bssid == "a4:2b:8c:11:3e:90"
    none = L.parse_nmcli_wifi(lx("nmcli_wifi_none_active.txt"))
    assert none is not None and not none.connected
    assert L.parse_nmcli_wifi("") is None


# ---- Unix ping and traceroute -------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("path", "sent", "received"),
    [
        ("linux/ping_partial_loss.txt", 10, 7),
        ("linux/ping_timeout.txt", 3, 0),
        ("linux/ping_busybox.txt", 3, 3),
        ("linux/ping_duplicates.txt", 2, 2),
        ("macos/ping_ok.txt", 3, 3),
        ("macos/ping_timeout.txt", 3, 0),
    ],
)
def test_unix_ping(path, sent, received):
    s = parse_ping_unix((FIX / path).read_text(encoding="utf-8"))
    assert s is not None and (s.sent, s.received) == (sent, received)


def test_unix_ping_quality_and_unreachable():
    lossy = parse_ping_unix(lx("ping_partial_loss.txt"))
    assert lossy is not None and lossy.loss_pct == pytest.approx(30.0)
    assert classify_quality(lossy) == "bad"
    assert parse_ping_unix(lx("ping_unreachable.txt"), expected=3) is None
    assert parse_ping_unix("PING x\n", expected=3) == parse_ping_unix("PING x", expected=3)
    assert parse_ping_unix("64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=5.0 ms", expected=3).received == 1  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("traceroute_isp_stop.txt", "isp"),
        ("traceroute_reached.txt", "beyond"),
        ("traceroute_nothing.txt", "local"),
    ],
)
def test_traceroute(name, expected):
    hops = L.parse_traceroute(lx(name))
    assert hops and classify_trace(hops, "1.1.1.1") == expected


# ---- macOS ---------------------------------------------------------------------------------------------------------
def test_macos_ifconfig_with_ports():
    ports = M.parse_hardware_ports(mx("hardware_ports.txt"))
    assert ports == {"en4": "Ethernet Adapter (en4)", "en0": "Wi-Fi", "bridge0": "Thunderbolt Bridge"}
    adapters = {a.name: a for a in M.parse_ifconfig(mx("ifconfig_wifi.txt"), ports)}
    assert adapters["en0"].kind == "wifi" and adapters["en0"].up
    assert adapters["en0"].addresses[0].ip == "192.168.0.14" and adapters["en0"].addresses[0].prefix == 24
    assert adapters["en4"].kind == "ethernet" and not adapters["en4"].up
    assert adapters["bridge0"].kind == "virtual"
    assert adapters["awdl0"].kind == "virtual"
    assert adapters["utun3"].kind == "vpn" and adapters["utun3"].up
    assert adapters["utun0"].kind == "vpn" and not adapters["utun0"].up  # macOS' own tunnel, not a VPN
    assert adapters["lo0"].kind == "loopback"


def test_macos_route_and_origin():
    r = M.parse_route_get(mx("route_get_default.txt"))
    assert r is not None and r.gateway == "192.168.0.1" and r.interface == "en0"
    vpn = M.parse_route_get(mx("route_get_vpn.txt"))
    assert vpn is not None and vpn.gateway is None and vpn.interface == "utun3"
    assert M.parse_route_get(mx("route_get_none.txt")) is None
    assert M.parse_networksetup_getinfo(mx("networksetup_getinfo_dhcp.txt")) == "dhcp"
    assert M.parse_networksetup_getinfo(mx("networksetup_getinfo_manual.txt")) == "static"
    assert M.parse_networksetup_getinfo("") == "unknown"


def test_macos_airport():
    w = M.parse_airport_json(mx("airport_connected.json"))
    assert w is not None and w.connected and w.rssi_dbm == -74 and w.noise_dbm == -93
    assert w.ssid is None  # redacted by macOS without Location permission
    off = M.parse_airport_json(mx("airport_disconnected.json"))
    assert off is not None and not off.connected
    assert M.parse_airport_json("{") is None
    assert M.parse_airport_json('{"SPAirPortDataType": []}') is None


def test_macos_scutil():
    on = M.parse_scutil_proxy(mx("scutil_proxy_on.txt"))
    assert on.http == "proxy.corp.example:8080" and on.https == "proxy.corp.example:8080"
    assert not M.parse_scutil_proxy(mx("scutil_proxy_off.txt")).configured
    pac = M.parse_scutil_proxy(mx("scutil_proxy_pac.txt"))
    assert pac.pac_url == "http://wpad.corp.example/wpad.dat" and pac.auto_detect
    assert M.parse_scutil_dns(mx("scutil_dns.txt")) == ["192.168.0.1", "1.1.1.1"]


def test_macos_static_address_classification():
    from diagnose.probes.parsers.types import Address

    # networksetup says Manual, the router 10.1.3.1 sits outside 10.1.2.0/24.
    addr = Address("10.1.2.50", 24, "static")
    assert classify_ip(addr, "10.1.3.1") == "static_ok"  # ip_config leaves the subnet check to subnet_sanity


def test_unlimited_dhcp_lease_is_recognised_from_the_route():
    """Seen on a cloud machine: the lease never expires, so `ip addr` has no "dynamic" flag."""
    addrs = L.parse_ip_addr_json(lx("ip_addr_container.json"))
    assert addrs["eth0"][0].origin == "static"
    dhcp = '[{"dst":"default","gateway":"192.0.2.1","dev":"eth0","protocol":"dhcp"}]'
    marked = L.mark_dhcp_routes(addrs, dhcp)
    assert marked["eth0"][0].origin == "dhcp" and marked["lo"][0].origin == "static"
    assert L.mark_dhcp_routes(addrs, lx("ip_route_default_container.json")) == addrs  # no protocol: unchanged
    assert L.mark_dhcp_routes(addrs, "not json") == addrs
    apipa = L.parse_ip_addr_json(lx("ip_addr_apipa.json"))
    assert L.mark_dhcp_routes(apipa, dhcp.replace("eth0", "enp0s31f6")) == apipa

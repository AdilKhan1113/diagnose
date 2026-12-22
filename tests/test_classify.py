"""Outcome rules shared by every OS."""

from __future__ import annotations

import pytest

from diagnose.probes.parsers import classify as C
from diagnose.probes.parsers.types import Adapter, Address, DefaultRoute, Hop, PingStats, WifiInfo

WIFI = Adapter("wlan0", "wifi", up=True, addresses=(Address("192.168.1.5", 24, "dhcp"),))
ETH_DOWN = Adapter("eth0", "ethernet", up=False)
ETH_UP = Adapter("eth0", "ethernet", up=True, addresses=(Address("10.0.0.5", 24, "static"),))
VPN = Adapter("tun0", "vpn", up=True, addresses=(Address("10.8.0.2", 32, "static"),))


def test_link():
    assert C.classify_link(None) == "inconclusive"
    assert C.classify_link([]) == "down"
    assert C.classify_link([ETH_DOWN, VPN]) == "down"  # a VPN adapter is not a physical link
    assert C.classify_link([ETH_DOWN, WIFI]) == "up"


def test_active_adapter_prefers_default_route():
    assert C.active_adapter([WIFI, ETH_UP], DefaultRoute("10.0.0.1", "eth0")) == ETH_UP
    assert C.active_adapter([ETH_DOWN, WIFI], None) == WIFI
    assert C.active_adapter([ETH_DOWN], None) == ETH_DOWN
    assert C.active_adapter([VPN], None) is None
    apipa_only = Adapter("eth1", "ethernet", up=True, addresses=(Address("169.254.1.1", 16, "apipa"),))
    assert C.active_adapter([apipa_only], None) == apipa_only


def test_ipv4_of_prefers_routable_address():
    a = Adapter(
        "x", "ethernet", True, addresses=(Address("169.254.1.1", 16, "apipa"), Address("10.0.0.2", 24))
    )
    assert C.ipv4_of(a) == Address("10.0.0.2", 24)
    assert C.ipv4_of(None) is None
    assert C.ipv4_of(Adapter("x", "ethernet", True)) is None


@pytest.mark.parametrize(
    ("address", "gateway", "expected"),
    [
        (None, None, "none"),
        (Address("169.254.4.4", 16, "unknown"), None, "apipa"),
        (Address("192.168.1.5", 24, "dhcp"), "192.168.1.1", "dhcp_ok"),
        (Address("192.168.1.5", 24, "static"), "192.168.1.1", "static_ok"),
        (Address("192.168.1.5", 24, "static"), None, "static_suspect"),  # no gateway
        (Address("192.168.1.0", 24, "static"), "192.168.1.1", "static_suspect"),  # network address
        (Address("192.168.1.255", 24, "static"), "192.168.1.1", "static_suspect"),  # broadcast
        (Address("10.0.0.5", 32, "static"), "10.0.0.1", "static_suspect"),  # implausible mask
        (Address("10.0.0.5", 24, "unknown"), "10.0.0.1", "dhcp_ok"),
        (Address("10.0.0.5", 24, "unknown"), None, "static_suspect"),
        (Address("not-an-ip", 24, "static"), "10.0.0.1", "static_suspect"),
    ],
)
def test_ip(address, gateway, expected):
    assert C.classify_ip(address, gateway) == expected


@pytest.mark.parametrize(
    ("address", "gateway", "expected"),
    [
        (Address("192.168.1.5", 24), "192.168.1.1", "ok"),
        (Address("192.168.1.5", 30), "192.168.1.1", "mismatch"),
        (Address("10.1.2.50", 24), "10.1.3.1", "mismatch"),
        (None, "10.0.0.1", "inconclusive"),
        (Address("192.168.1.5", 24), None, "inconclusive"),
        (Address("169.254.1.1", 16), "169.254.1.254", "inconclusive"),
        (Address("192.168.1.5", 24), "fe80::1", "inconclusive"),
    ],
)
def test_subnet(address, gateway, expected):
    assert C.classify_subnet(address, gateway) == expected


def test_wifi():
    connected = WifiInfo("wlan0", connected=True, rssi_dbm=-55)
    assert C.classify_wifi(None, None, None) == "inconclusive"
    assert C.classify_wifi([ETH_UP], None, None) == "not_wifi"
    assert C.classify_wifi([ETH_UP, WIFI], DefaultRoute("10.0.0.1", "eth0"), connected) == "not_wifi"
    assert C.classify_wifi([WIFI], None, None) == "inconclusive"  # details unreadable
    assert C.classify_wifi([WIFI], None, WifiInfo("wlan0", connected=False)) == "disconnected"
    assert C.classify_wifi([WIFI], None, connected) == "strong"
    assert C.classify_wifi([WIFI], None, WifiInfo("wlan0", True, rssi_dbm=-78)) == "weak"
    assert C.classify_wifi([WIFI], None, WifiInfo("wlan0", True, rssi_dbm=-85)) == "very_weak"
    assert C.classify_wifi([WIFI], None, WifiInfo("wlan0", True, signal_percent=34)) == "very_weak"  # -83 dBm
    assert C.classify_wifi([WIFI], None, WifiInfo("wlan0", True, signal_percent=60)) == "strong"  # -70 dBm
    assert C.classify_wifi([WIFI], None, WifiInfo("wlan0", True, signal_percent=59)) == "weak"
    assert C.classify_wifi([WIFI], None, WifiInfo("wlan0", True)) == "inconclusive"
    assert C.percent_to_dbm(100) == -50 and C.percent_to_dbm(0) == -100


def test_reachable_and_quality():
    assert C.classify_reachable([]) == "inconclusive"
    assert C.classify_reachable([None, None]) == "inconclusive"
    assert C.classify_reachable([PingStats(3, 0), None]) == "fail"
    assert C.classify_reachable([PingStats(3, 0), PingStats(3, 1, (5.0,))]) == "ok"
    good = PingStats(20, 20, tuple([20.0] * 20))
    assert C.classify_quality(good) == "good"
    assert C.classify_quality(PingStats(20, 19, tuple([20.0] * 19))) == "degraded"  # 5% loss
    assert C.classify_quality(PingStats(20, 17, tuple([20.0] * 17))) == "bad"  # 15% loss
    assert C.classify_quality(PingStats(20, 20, tuple([450.0] * 20))) == "bad"  # slow
    assert C.classify_quality(PingStats(20, 20, tuple([10.0, 90.0] * 10))) == "degraded"  # jittery
    assert C.classify_quality(PingStats(20, 0)) == "inconclusive"
    assert C.classify_quality(None) == "inconclusive"


def test_ping_stats_maths():
    s = PingStats(4, 3, (10.0, 20.0, 15.0))
    assert s.loss_pct == 25.0 and s.avg_ms == 15.0 and s.jitter_ms == 7.5
    assert PingStats(0, 0).loss_pct == 100.0
    assert PingStats(1, 1, (5.0,)).jitter_ms == 0.0
    assert PingStats(1, 0).jitter_ms is None and PingStats(1, 0).avg_ms is None
    assert s.merge(PingStats(2, 2, (1.0, 2.0))) == PingStats(6, 5, (10.0, 20.0, 15.0, 1.0, 2.0))


def test_trace():
    H = Hop
    assert C.classify_trace([], "1.1.1.1") == "inconclusive"
    assert C.classify_trace([H(1, None), H(2, None)], "1.1.1.1") == "local"
    assert C.classify_trace([H(1, "192.168.1.1"), H(2, None)], "1.1.1.1") == "isp"
    assert C.classify_trace([H(1, "192.168.1.1"), H(2, "100.64.0.1"), H(3, None)], "1.1.1.1") == "isp"
    assert C.classify_trace([H(1, "192.168.1.1"), H(2, "1.1.1.1")], "1.1.1.1") == "beyond"
    public = [H(1, "192.168.1.1"), H(2, "62.1.1.1"), H(3, "62.1.1.2"), H(4, "62.1.1.3"), H(5, None)]
    assert C.classify_trace(public, "1.1.1.1") == "beyond"
    # The gateway ignores traceroute but later hops answer: not a local fault.
    assert C.classify_trace([H(1, None), H(2, "62.1.1.1"), H(6, "62.1.1.9")], "1.1.1.1") == "beyond"


def test_is_apipa():
    assert C.is_apipa("169.254.0.1") and not C.is_apipa("10.0.0.1") and not C.is_apipa("garbage")


# ---- found on real machines in CI: VMs and full-tunnel VPNs -------------------------------------------------
HYPERV = Adapter("Ethernet 3", "virtual", up=True, addresses=(Address("10.1.0.4", 20, "dhcp"),))


def test_virtual_machine_network_card_counts_as_a_link():
    route = DefaultRoute("10.1.0.1", "Ethernet 3")
    assert C.classify_link([HYPERV], route) == "up"  # it carries the default route
    assert C.classify_link([HYPERV], None) == "down"  # an idle virtual switch proves nothing
    assert C.classify_link([ETH_DOWN, VPN], DefaultRoute(None, "tun0")) == "down"  # nor does a tunnel


def test_full_tunnel_vpn_looks_at_the_adapter_underneath():
    route = DefaultRoute(None, "tun0")
    lan, tunnelled = C.lan_adapter([VPN, WIFI], route)
    assert lan == WIFI and tunnelled
    assert C.classify_ip(C.ipv4_of(lan), None, gateway_known=False) == "dhcp_ok"
    assert C.classify_wifi([VPN, WIFI], route, WifiInfo("wlan0", True, rssi_dbm=-50)) == "strong"
    assert C.classify_wifi([VPN, ETH_UP, Adapter("wlan0", "wifi", up=False)], route, None) == "not_wifi"
    static = Address("192.168.1.5", 24, "static")
    assert C.classify_ip(static, None, gateway_known=False) == "static_ok"
    assert C.classify_ip(static, None) == "static_suspect"  # without a VPN, a missing gateway is a fault
    assert C.lan_adapter([WIFI], DefaultRoute("192.168.1.1", "wlan0")) == (WIFI, False)

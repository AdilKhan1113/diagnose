"""Windows parsers against fixtures (English, German, French, Japanese; normal, edge and broken)."""

from __future__ import annotations

from pathlib import Path

import pytest

from diagnose.probes.parsers import windows as W
from diagnose.probes.parsers.classify import classify_ip, classify_reachable, classify_wifi
from diagnose.probes.parsers.ping import parse_ping_windows

FIX = Path(__file__).parent / "fixtures" / "windows"


def fx(name: str) -> str:
    return (FIX / name).read_bytes().decode("utf-8")


# ---- PowerShell snapshot --------------------------------------------------------------------------------------
def test_snapshot_wifi_dhcp():
    snap = W.parse_snapshot_json(fx("ps_snapshot_wifi_dhcp.json"))
    assert snap is not None
    adapters = {a.name: a for a in W.snapshot_adapters(snap)}
    assert adapters["Wi-Fi"].kind == "wifi" and adapters["Wi-Fi"].up
    assert adapters["Ethernet"].kind == "ethernet" and not adapters["Ethernet"].up
    assert adapters["vEthernet (WSL)"].kind == "virtual"
    assert adapters["Wi-Fi"].addresses[0].origin == "dhcp"
    assert adapters["Ethernet"].addresses[0].origin == "apipa"
    assert adapters["Wi-Fi"].mac == "3c:9c:0f:11:22:33"
    assert "Loopback Pseudo-Interface 1" not in adapters  # not in Get-NetAdapter; its 127.0.0.1 is dropped
    route = W.snapshot_route(snap)
    assert route is not None and route.gateway == "192.168.1.1" and route.interface == "Wi-Fi"
    assert W.snapshot_dns(snap, "Wi-Fi") == ["192.168.1.1"]


def test_snapshot_single_objects_and_enum_names():
    snap = W.parse_snapshot_json(fx("ps_snapshot_single_objects_ps7.json"))
    assert snap is not None
    [adapter] = W.snapshot_adapters(snap)
    assert adapter.kind == "ethernet" and adapter.up
    assert adapter.addresses[0].origin == "static"
    assert W.snapshot_dns(snap, None) == ["10.10.0.10"]  # a bare string, not a list
    route = W.snapshot_route(snap)
    assert route is not None
    assert classify_ip(adapter.addresses[0], route.gateway) == "static_ok"


def test_snapshot_bom_apipa_and_null_routes():
    snap = W.parse_snapshot_json(fx("ps_snapshot_apipa_bom.json"))
    assert snap is not None
    [adapter] = W.snapshot_adapters(snap)
    assert adapter.addresses[0].origin == "apipa"
    assert W.snapshot_route(snap) is None
    assert classify_ip(adapter.addresses[0], None) == "apipa"


def test_snapshot_vpn_and_duplicate_address():
    snap = W.parse_snapshot_json(fx("ps_snapshot_vpn_duplicate.json"))
    assert snap is not None
    adapters = {a.name: a for a in W.snapshot_adapters(snap)}
    assert adapters["Ethernet 2"].kind == "vpn"
    assert adapters["WLAN"].kind == "wifi" and not adapters["WLAN"].enabled
    # The duplicate 192.168.0.50 is dropped; only the APIPA fallback remains.
    assert [x.ip for x in adapters["Ethernet"].addresses] == ["169.254.12.9"]
    route = W.snapshot_route(snap)
    assert (
        route is not None and route.interface == "Ethernet 2" and route.gateway is None
    )  # on-link VPN default


@pytest.mark.parametrize("text", ["", "not json", "[1, 2]", fx("ps_error.txt")])
def test_snapshot_rejects_garbage(text):
    assert W.parse_snapshot_json(text) is None


def test_as_list():
    assert W.as_list(None) == []
    assert W.as_list({"a": 1}) == [{"a": 1}]
    assert W.as_list([{"a": 1}, 3]) == [{"a": 1}]
    assert W.as_list("x") == []


# ---- ipconfig /all fallback -------------------------------------------------------------------------------------
def test_ipconfig_english():
    adapters, route, dns = W.parse_ipconfig_all(fx("ipconfig_all_en.txt"))
    by = {a.name: a for a in adapters}
    assert set(by) == {"Ethernet", "Wi-Fi"}
    assert not by["Ethernet"].up  # "Media disconnected"
    assert by["Wi-Fi"].kind == "wifi"
    assert by["Wi-Fi"].addresses[0].ip == "192.168.1.23"
    assert by["Wi-Fi"].addresses[0].prefix == 24
    assert by["Wi-Fi"].addresses[0].origin == "dhcp"
    assert route is not None and route.gateway == "192.168.1.1"  # IPv4 on the continuation line
    assert dns == ["192.168.1.1", "1.1.1.1"]


def test_ipconfig_german_static():
    adapters, route, dns = W.parse_ipconfig_all(fx("ipconfig_all_de.txt"))
    [eth] = adapters
    assert eth.name == "Ethernet" and eth.kind == "ethernet"
    assert eth.addresses[0].origin == "static" and eth.addresses[0].prefix == 16
    assert route is not None and route.gateway == "192.168.178.1"
    assert dns == ["192.168.178.1"]


def test_ipconfig_french_apipa():
    adapters, route, dns = W.parse_ipconfig_all(fx("ipconfig_all_fr_apipa.txt"))
    [wifi] = adapters
    assert wifi.kind == "wifi"
    assert wifi.addresses[0].ip == "169.254.37.102" and wifi.addresses[0].origin == "apipa"
    assert route is None and dns == []


def test_ipconfig_garbage():
    assert W.parse_ipconfig_all("nothing useful here") == ([], None, [])


# ---- route print ------------------------------------------------------------------------------------------------
def test_route_print_english():
    route = W.parse_route_print(fx("route_print_en.txt"))
    assert route is not None and route.gateway == "192.168.1.1" and route.interface == "192.168.1.23"


def test_route_print_german_on_link_vpn_wins_by_metric():
    route = W.parse_route_print(fx("route_print_de_vpn.txt"))
    assert route is not None
    assert route.gateway is None  # "Auf Verbindung" (on-link)
    assert route.interface == "10.212.134.200" and route.metric == 1


def test_route_print_none():
    assert W.parse_route_print("") is None


# ---- ping -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("name", "sent", "received", "avg"),
    [
        ("ping_ok_en.txt", 3, 3, 4 / 3),  # "<1ms" is read as 1 ms: an upper bound
        ("ping_partial_de.txt", 4, 3, (18 + 344 + 21) / 3),
        ("ping_ok_fr.txt", 3, 3, 14.0),
        ("ping_ok_ja.txt", 3, 3, 9.0),
        ("ping_timeout_en.txt", 3, 0, None),
        ("ping_general_failure.txt", 3, 0, None),
    ],
)
def test_windows_ping(name, sent, received, avg):
    s = parse_ping_windows(fx(name))
    assert s is not None
    assert (s.sent, s.received) == (sent, received)
    assert s.avg_ms == (pytest.approx(avg) if avg is not None else None)


def test_windows_ping_destination_unreachable_is_not_success():
    s = parse_ping_windows(fx("ping_unreachable_en.txt"))
    assert s is not None and s.sent == 3 and s.received == 0  # the summary claims 3 received
    assert classify_reachable([s]) == "fail"


def test_windows_ping_without_summary_uses_expected():
    s = parse_ping_windows("Reply from 1.1.1.1: bytes=32 time=5ms TTL=57", expected=3)
    assert s is not None and s.sent == 3 and s.received == 1
    assert parse_ping_windows("garbage") is None
    assert parse_ping_windows("Reply from 1.1.1.1: bytes=32 TTL=57").rtts_ms == (0.0,)  # type: ignore[union-attr]


# ---- netsh wlan -------------------------------------------------------------------------------------------------
def test_netsh_connected_with_rssi():
    w = W.parse_netsh_wlan(fx("netsh_wlan_connected_en.txt"))
    assert w is not None and w.connected
    assert w.ssid == "Home-5G" and w.bssid == "a4:2b:8c:11:3e:90"
    assert w.signal_percent == 91 and w.rssi_dbm == -49 and w.channel == "36"


def test_netsh_german_weak():
    w = W.parse_netsh_wlan(fx("netsh_wlan_weak_de.txt"))
    assert w is not None and w.connected and w.signal_percent == 34 and w.rssi_dbm is None
    assert w.ssid == "FRITZ!Box 7590 XY" and w.channel == "6"
    from diagnose.probes.parsers.types import Adapter

    adapters = [Adapter(name="WLAN", kind="wifi", up=True)]
    assert classify_wifi(adapters, None, w) == "very_weak"  # 34% ≈ -83 dBm


def test_netsh_disconnected_no_interface_and_location_denied():
    w = W.parse_netsh_wlan(fx("netsh_wlan_disconnected_en.txt"))
    assert w is not None and not w.connected and w.interface == "Wi-Fi"
    assert W.parse_netsh_wlan(fx("netsh_wlan_no_interface_en.txt")) is None
    assert W.parse_netsh_wlan(fx("netsh_wlan_location_denied.txt")) is None


# ---- proxy ------------------------------------------------------------------------------------------------------
def test_registry_proxy():
    on = W.parse_reg_proxy(fx("reg_proxy_enabled.txt"))
    assert on.configured and on.http == on.https == "10.0.0.8:3128"
    pac = W.parse_reg_proxy(fx("reg_proxy_disabled_pac.txt"))
    assert pac.http is None and pac.pac_url == "http://wpad.corp.example/proxy.pac" and pac.configured
    per = W.parse_reg_proxy(fx("reg_proxy_per_protocol.txt"))
    assert per.http == "proxy.example:80" and per.https == "proxy.example:443"
    assert not W.parse_reg_proxy("").configured


def test_winhttp_proxy():
    assert W.parse_netsh_winhttp(fx("netsh_winhttp_direct_en.txt")) is None
    assert W.parse_netsh_winhttp(fx("netsh_winhttp_proxy_en.txt")) == "proxy.corp.example:8080"


# ---- tracert ----------------------------------------------------------------------------------------------------
def test_tracert():
    from diagnose.probes.parsers.classify import classify_trace

    hops = W.parse_tracert(fx("tracert_isp_stop_en.txt"))
    assert [h.address for h in hops] == ["192.168.1.1", None, None, None]
    assert classify_trace(hops, "1.1.1.1") == "isp"
    hops = W.parse_tracert(fx("tracert_reached_de.txt"))
    assert hops[-1].address == "1.1.1.1" and hops[2].address is None
    assert classify_trace(hops, "1.1.1.1") == "beyond"


def test_adapter_kind_rules():
    assert W.adapter_kind({"InterfaceDescription": "TAP-Windows Adapter V9"}) == "vpn"
    assert W.adapter_kind({"InterfaceDescription": "Bluetooth Device (Personal Area Network)"}) == "virtual"
    assert W.adapter_kind({"Name": "Ethernet 3"}) == "ethernet"
    assert W.adapter_kind({"Name": "Mystery"}) == "other"

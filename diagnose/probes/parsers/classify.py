"""Turn structured network facts into test outcomes. Identical rules on every OS.

Thresholds are named constants so tests, docs and the knowledge base descriptions agree.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Sequence

from diagnose.probes.parsers.types import Adapter, Address, DefaultRoute, Hop, PingStats, WifiInfo

STRONG_RSSI_DBM = -70.0  # -70 dBm or better: reliable for normal use (≈ 60% on Windows' scale)
VERY_WEAK_RSSI_DBM = -80.0  # below -80 dBm (≈ 40%): frames are lost and retried constantly
LOSS_GOOD_PCT, LOSS_BAD_PCT = 2.0, 10.0
RTT_GOOD_MS, RTT_BAD_MS = 150.0, 400.0
JITTER_GOOD_MS = 30.0
CLOCK_SKEW_S = 300.0  # 5 minutes: Kerberos' tolerance, and far below what breaks TLS
DNS_SLOW_S = 1.5

PHYSICAL = ("ethernet", "wifi", "other")


def percent_to_dbm(percent: float) -> float:
    """Windows reports Wi-Fi quality as 0–100%, mapped linearly from −100 dBm (0%) to −50 dBm (100%)."""
    return percent / 2.0 - 100.0


def is_apipa(ip: str) -> bool:
    try:
        return ipaddress.IPv4Address(ip) in ipaddress.IPv4Network("169.254.0.0/16")
    except ValueError:
        return False


def physical(adapters: Sequence[Adapter]) -> list[Adapter]:
    return [a for a in adapters if a.kind in PHYSICAL]


def active_adapter(adapters: Sequence[Adapter], route: DefaultRoute | None) -> Adapter | None:
    """The adapter the traffic actually uses: the default route's, else the first physical one with a link."""
    if route and route.interface:
        for a in adapters:
            if a.name == route.interface:
                return a
    phys = physical(adapters)
    for a in phys:
        if a.up and any(not is_apipa(x.ip) for x in a.addresses):
            return a
    for a in phys:
        if a.up:
            return a
    return phys[0] if phys else None


def lan_adapter(adapters: Sequence[Adapter], route: DefaultRoute | None) -> tuple[Adapter | None, bool]:
    """The adapter on the local network, and whether a VPN tunnel sits on top of it.

    With a full-tunnel VPN the default route points at the tunnel. The local-network tests still have to look
    at the Wi-Fi or Ethernet adapter underneath: the tunnel's own address says nothing about the LAN.
    """
    active = active_adapter(adapters, route)
    if active is not None and active.kind == "vpn":
        return active_adapter([a for a in adapters if a.kind != "vpn"], None), True
    return active, False


def ipv4_of(adapter: Adapter | None) -> Address | None:
    if adapter is None:
        return None
    usable = [a for a in adapter.addresses if not a.ip.startswith("127.")]
    non_apipa = [a for a in usable if not is_apipa(a.ip)]
    best = non_apipa or usable
    return best[0] if best else None


# ---- link_status ----------------------------------------------------------------------------------------
def linked_adapters(adapters: Sequence[Adapter], route: DefaultRoute | None = None) -> list[Adapter]:
    """Adapters that prove a link: physical ones that are up, plus whichever adapter carries the default
    route. On a virtual machine that is the hypervisor's network card, which looks "virtual"."""
    carrier = lan_adapter(adapters, route)[0] if route else None
    return [a for a in adapters if a.up and (a.kind in PHYSICAL or a is carrier)]


def classify_link(adapters: Sequence[Adapter] | None, route: DefaultRoute | None = None) -> str:
    if adapters is None:
        return "inconclusive"
    return "up" if linked_adapters(adapters, route) else "down"


# ---- ip_config -----------------------------------------------------------------------------------------
def _invalid_host(addr: Address) -> bool:
    try:
        net = ipaddress.IPv4Network(f"{addr.ip}/{addr.prefix}", strict=False)
        ip = ipaddress.IPv4Address(addr.ip)
    except ValueError:
        return True
    if addr.prefix < 8 or addr.prefix > 30:
        return True
    return ip in (net.network_address, net.broadcast_address)


def classify_ip(address: Address | None, gateway: str | None, gateway_known: bool = True) -> str:
    """`gateway_known=False`: a VPN hides the router's address, so a missing gateway proves nothing."""
    if address is None:
        return "none"
    if is_apipa(address.ip) or address.origin == "apipa":
        return "apipa"
    suspicious = (gateway is None and gateway_known) or _invalid_host(address)
    if address.origin == "dhcp":
        return "dhcp_ok"
    if address.origin == "static":
        return "static_suspect" if suspicious else "static_ok"
    # Origin unknown (no OS source for it): flag only visibly broken settings.
    return "static_suspect" if suspicious else "dhcp_ok"


# ---- subnet_sanity -------------------------------------------------------------------------------------
def classify_subnet(address: Address | None, gateway: str | None) -> str:
    if address is None or gateway is None or is_apipa(address.ip):
        return "inconclusive"
    try:
        net = ipaddress.IPv4Network(f"{address.ip}/{address.prefix}", strict=False)
        gw = ipaddress.IPv4Address(gateway)
    except ValueError:
        return "inconclusive"
    return "ok" if gw in net else "mismatch"


# ---- wifi_signal ----------------------------------------------------------------------------------------
def classify_wifi(
    adapters: Sequence[Adapter] | None, route: DefaultRoute | None, wifi: WifiInfo | None
) -> str:
    """strong / weak / very_weak / disconnected / not_wifi (or inconclusive when Wi-Fi state can't be read)."""
    if adapters is None:
        return "inconclusive"
    wifi_adapters = [a for a in adapters if a.kind == "wifi"]
    if not wifi_adapters:
        return "not_wifi"
    active, _ = lan_adapter(adapters, route)
    wired_in_use = active is not None and active.kind != "wifi" and active.up
    if wired_in_use:
        return "not_wifi"
    if wifi is None:
        # A Wi-Fi adapter exists but its details couldn't be read (permission, missing tool).
        return "inconclusive"
    if not wifi.connected:
        return "disconnected"
    rssi = wifi.rssi_dbm
    if rssi is None and wifi.signal_percent is not None:
        rssi = percent_to_dbm(wifi.signal_percent)
    if rssi is None:
        return "inconclusive"
    if rssi >= STRONG_RSSI_DBM:
        return "strong"
    return "weak" if rssi >= VERY_WEAK_RSSI_DBM else "very_weak"


# ---- pings ----------------------------------------------------------------------------------------------
def classify_reachable(stats: Sequence[PingStats | None]) -> str:
    """ok if any reply arrived from any target; inconclusive if no ping output could be read at all."""
    readable = [s for s in stats if s is not None]
    if not readable:
        return "inconclusive"
    return "ok" if any(s.received > 0 for s in readable) else "fail"


def classify_quality(stats: PingStats | None) -> str:
    if stats is None or stats.received == 0:
        return "inconclusive"  # no path at all is ping_public_ip's job, not a quality reading
    avg = stats.avg_ms or 0.0
    jitter = stats.jitter_ms or 0.0
    if stats.loss_pct >= LOSS_BAD_PCT or avg >= RTT_BAD_MS:
        return "bad"
    if stats.loss_pct <= LOSS_GOOD_PCT and avg < RTT_GOOD_MS and jitter < JITTER_GOOD_MS:
        return "good"
    return "degraded"


# ---- traceroute -----------------------------------------------------------------------------------------
def _is_private(ip: str) -> bool:
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return a.is_private or a in ipaddress.IPv4Network("100.64.0.0/10")


def classify_trace(hops: Sequence[Hop], target: str) -> str:
    """Where does the path stop?

    local  = not even the first hop (the gateway) answered, and nothing after it did;
    isp    = the first hop answered but the path stops within a few hops after it;
    beyond = the destination was reached, or at least three public hops / six hops answered.
    Silent hops in the middle are normal (many routers don't send ICMP time-exceeded).
    """
    if not hops:
        return "inconclusive"
    answered = [h for h in hops if h.address]
    if any(h.address == target for h in answered):
        return "beyond"
    after_first = [h for h in answered if h.index > 1]
    if not after_first:
        return "isp" if any(h.index == 1 for h in answered) else "local"
    public = [h for h in after_first if not _is_private(h.address or "")]
    if len(public) >= 3 or after_first[-1].index >= 6:
        return "beyond"
    return "isp"

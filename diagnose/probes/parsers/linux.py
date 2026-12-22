"""Linux: iproute2 JSON, sysfs, /proc files, resolv.conf, iw, nmcli and traceroute output."""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from diagnose.probes.parsers.types import (
    Adapter,
    AdapterKind,
    Address,
    DefaultRoute,
    Hop,
    Origin,
    WifiInfo,
)

VPN_PREFIXES = ("tun", "tap", "wg", "ppp", "vpn", "ipsec", "tailscale", "zt", "utun", "nordlynx", "proton")
VIRTUAL_PREFIXES = (
    "veth", "docker", "br-", "virbr", "vmnet", "vboxnet", "cni", "flannel", "cali", "lxc", "lxd",
    "podman", "ifb", "dummy", "kube", "weave", "vxlan", "genev", "sit", "gre", "ip6tnl",
)  # fmt: skip


def adapter_kind(name: str, sysfs: Mapping[str, Any]) -> AdapterKind:
    """Classify an interface from its name and sysfs attributes (type, uevent DEVTYPE, wireless dir)."""
    uevent = str(sysfs.get("uevent", ""))
    devtype = ""
    for line in uevent.splitlines():
        if line.startswith("DEVTYPE="):
            devtype = line.split("=", 1)[1].strip()
    iftype = str(sysfs.get("type", "")).strip()
    if name == "lo" or iftype == "772":
        return "loopback"
    if sysfs.get("wireless") or devtype == "wlan":
        return "wifi"
    if devtype in ("wireguard",) or name.startswith(VPN_PREFIXES) or iftype in ("65534", "512"):
        return "vpn"  # 65534 = ARPHRD_NONE (tun), 512 = ARPHRD_PPP
    if devtype in ("bridge", "vlan", "bond", "veth") or name.startswith(VIRTUAL_PREFIXES):
        return "virtual"
    if iftype == "1":
        return "ethernet"
    return "other"


def parse_sysfs_snapshot(
    snapshot: Mapping[str, Mapping[str, Any]],
) -> dict[str, tuple[AdapterKind, bool, str | None]]:
    """{ifname: sysfs attributes} → {ifname: (kind, has_link, mac)}.

    has_link uses operstate "up", or carrier 1 when operstate is "unknown" (tun devices, some drivers).
    """
    out: dict[str, tuple[AdapterKind, bool, str | None]] = {}
    for name, attrs in snapshot.items():
        oper = str(attrs.get("operstate", "")).strip().lower()
        carrier = str(attrs.get("carrier", "")).strip()
        up = oper == "up" or (oper == "unknown" and carrier == "1")
        mac = str(attrs.get("address", "")).strip() or None
        out[name] = (adapter_kind(name, attrs), up, mac)
    return out


def parse_ip_addr_json(text: str) -> dict[str, list[Address]]:
    """`ip -j -4 addr show` → {ifname: [Address]}. `dynamic` flag = learned by DHCP; otherwise static."""
    try:
        data = json.loads(text or "[]")
    except json.JSONDecodeError:
        return {}
    out: dict[str, list[Address]] = {}
    for iface in data if isinstance(data, list) else []:
        name = iface.get("ifname")
        if not name:
            continue
        addrs = out.setdefault(name, [])
        for a in iface.get("addr_info", []):
            if a.get("family") != "inet" or "local" not in a:
                continue
            ip = a["local"]
            origin: Origin
            if ip.startswith("169.254."):
                origin = "apipa"
            elif a.get("dynamic"):
                origin = "dhcp"
            else:
                origin = "static"
            addrs.append(Address(ip=ip, prefix=int(a.get("prefixlen", 32)), origin=origin))
    return out


def mark_dhcp_routes(addresses: Mapping[str, list[Address]], route_json: str) -> dict[str, list[Address]]:
    """Addresses on an interface whose default route came from DHCP are DHCP addresses.

    `dynamic` is only set on addresses that expire. A lease without an end (common on cloud machines) looks
    static in `ip addr`, but the DHCP client still labels the route it installed with "protocol": "dhcp".
    """
    try:
        data = json.loads(route_json or "[]")
    except json.JSONDecodeError:
        data = []
    devs = {r.get("dev") for r in data if isinstance(r, dict) and r.get("protocol") == "dhcp"}
    return {
        name: [replace(a, origin="dhcp") if name in devs and a.origin == "static" else a for a in addrs]
        for name, addrs in addresses.items()
    }


def parse_ip_route_json(text: str) -> DefaultRoute | None:
    """`ip -j -4 route show default` → the default route with the lowest metric."""
    try:
        data = json.loads(text or "[]")
    except json.JSONDecodeError:
        return None
    routes = [r for r in data if isinstance(r, dict) and r.get("dst") == "default"]
    if not routes:
        return None
    best = min(routes, key=lambda r: int(r.get("metric", 0)))
    return DefaultRoute(
        gateway=best.get("gateway"), interface=best.get("dev"), metric=int(best.get("metric", 0))
    )


def _hex_ip(h: str) -> str:
    """/proc/net/route stores IPv4 addresses as little-endian hex: 010200C0 → 192.0.2.1."""
    return str(ipaddress.IPv4Address(bytes.fromhex(h)[::-1]))


def parse_proc_net_route(text: str) -> DefaultRoute | None:
    """Fallback when `ip` is missing: the default route from /proc/net/route."""
    best: DefaultRoute | None = None
    for line in text.splitlines()[1:]:
        cols = line.split()
        if len(cols) < 8:
            continue
        iface, dest, gw, flags, metric, mask = cols[0], cols[1], cols[2], cols[3], cols[6], cols[7]
        try:
            if dest != "00000000" or mask != "00000000" or not (int(flags, 16) & 0x1):
                continue
            gateway = _hex_ip(gw) if gw != "00000000" else None
            route = DefaultRoute(gateway=gateway, interface=iface, metric=int(metric))
        except ValueError:
            continue
        if best is None or route.metric < best.metric:
            best = route
    return best


def parse_resolv_conf(text: str) -> list[str]:
    servers = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].split(";", 1)[0].strip()
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            servers.append(parts[1])
    return servers


def parse_resolvectl_dns(text: str) -> list[str]:
    """`resolvectl dns` → upstream servers per link, e.g. 'Link 2 (wlp2s0): 192.168.1.1 1.1.1.1'."""
    servers: list[str] = []
    for line in text.splitlines():
        if ":" not in line:
            continue
        for token in line.split(":", 1)[1].split():
            try:
                ipaddress.ip_address(token.split("#")[0])
            except ValueError:
                continue
            if token not in servers:
                servers.append(token.split("#")[0])
    return servers


def parse_proc_net_wireless(text: str) -> dict[str, tuple[float, float]]:
    """/proc/net/wireless → {iface: (link_quality, signal_level_dbm)} for associated interfaces only."""
    out: dict[str, tuple[float, float]] = {}
    for line in text.splitlines()[2:]:
        if ":" not in line:
            continue
        name, rest = line.split(":", 1)
        cols = rest.split()
        if len(cols) < 3:
            continue
        try:
            quality = float(cols[1].rstrip("."))
            level = float(cols[2].rstrip("."))
        except ValueError:
            continue
        if level > 0:  # some drivers report an unsigned value: 256 - |dBm|
            level -= 256
        out[name.strip()] = (quality, level)
    return out


def parse_iw_link(text: str, interface: str | None = None) -> WifiInfo | None:
    """`iw dev <if> link` → WifiInfo. 'Not connected.' means the radio is on but not associated."""
    if not text.strip():
        return None
    if "Not connected" in text:
        return WifiInfo(interface=interface, connected=False)
    m_bssid = re.search(r"Connected to ([0-9a-fA-F:]{17})", text)
    if not m_bssid:
        return None
    ssid = re.search(r"^\s*SSID:\s*(.+)$", text, re.MULTILINE)
    sig = re.search(r"signal:\s*(-?\d+(?:\.\d+)?)\s*dBm", text)
    freq = re.search(r"freq:\s*(\d+(?:\.\d+)?)", text)
    return WifiInfo(
        interface=interface,
        connected=True,
        ssid=ssid.group(1).strip() if ssid else None,
        bssid=m_bssid.group(1).lower(),
        rssi_dbm=float(sig.group(1)) if sig else None,
        channel=f"{freq.group(1)} MHz" if freq else None,
    )


def _split_nmcli(line: str) -> list[str]:
    """nmcli -t output escapes ':' inside fields as '\\:'."""
    parts, cur, esc = [], [], False
    for ch in line:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return parts


def parse_nmcli_wifi(text: str) -> WifiInfo | None:
    """`nmcli -t -f ACTIVE,SSID,SIGNAL,BSSID,CHAN,DEVICE dev wifi` → the active network, if any."""
    rows = [_split_nmcli(line) for line in text.splitlines() if line.strip()]
    rows = [r for r in rows if len(r) >= 6]
    if not rows:
        return None
    for r in rows:
        if r[0] in ("yes", "*"):
            signal = int(r[2]) if r[2].isdigit() else None
            return WifiInfo(
                interface=r[5] or None,
                connected=True,
                ssid=r[1] or None,
                bssid=r[3].lower() or None,
                signal_percent=signal,
                channel=r[4] or None,
            )
    return WifiInfo(interface=rows[0][5] or None, connected=False)


_TRACE_LINE = re.compile(r"^\s*(\d+)\s+(.*)$")
_IPV4 = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
_RTT = re.compile(r"([\d.]+)\s*ms")


def parse_traceroute(text: str) -> list[Hop]:
    """`traceroute -n` (Linux and macOS): one line per hop, '*' where a hop didn't answer."""
    hops = []
    for line in text.splitlines():
        if line.lower().startswith("traceroute"):
            continue
        m = _TRACE_LINE.match(line)
        if not m:
            continue
        rest = m.group(2)
        ip = _IPV4.search(rest)
        rtt = _RTT.search(rest)
        hops.append(
            Hop(
                index=int(m.group(1)),
                address=ip.group(1) if ip else None,
                rtt_ms=float(rtt.group(1)) if rtt else None,
            )
        )
    return hops


def build_adapters(
    sysfs: Mapping[str, tuple[AdapterKind, bool, str | None]], addresses: Mapping[str, list[Address]]
) -> list[Adapter]:
    return [
        Adapter(
            name=name,
            kind=kind,
            up=up,
            addresses=tuple(addresses.get(name, [])),
            mac=mac,
        )
        for name, (kind, up, mac) in sorted(sysfs.items())
    ]

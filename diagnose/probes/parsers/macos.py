"""macOS: ifconfig, route, networksetup, system_profiler (JSON) and scutil output.

Commands run with LC_ALL=C, so labels are English. system_profiler's JSON keys are fixed identifiers.
"""

from __future__ import annotations

import ipaddress
import json
import re
from typing import Any

from diagnose.probes.parsers.types import (
    Adapter,
    AdapterKind,
    Address,
    DefaultRoute,
    Origin,
    ProxySettings,
    WifiInfo,
)

VIRTUAL_PREFIXES = ("bridge", "awdl", "llw", "anpi", "ap", "gif", "stf", "vmenet", "vmnet", "XHC", "pktap")
VPN_PREFIXES = ("utun", "ppp", "ipsec", "tun", "tap", "wg")


def parse_hardware_ports(text: str) -> dict[str, str]:
    """`networksetup -listallhardwareports` → {device: hardware port name}, e.g. {'en0': 'Wi-Fi'}."""
    out: dict[str, str] = {}
    port = None
    for line in text.splitlines():
        if line.startswith("Hardware Port:"):
            port = line.split(":", 1)[1].strip()
        elif line.startswith("Device:") and port:
            out[line.split(":", 1)[1].strip()] = port
            port = None
    return out


def _kind(name: str, port: str | None) -> AdapterKind:
    if name.startswith("lo"):
        return "loopback"
    if port and re.search(r"Wi-?Fi|AirPort", port, re.I):
        return "wifi"
    if name.startswith(VPN_PREFIXES):
        return "vpn"
    if name.startswith(VIRTUAL_PREFIXES) or (port and re.search(r"Bridge|Thunderbolt Bridge", port)):
        return "virtual"
    if port and re.search(r"Ethernet|LAN|USB|Thunderbolt", port, re.I):
        return "ethernet"
    if name.startswith("en"):
        return "ethernet"
    return "other"


def _mask_to_prefix(mask: str) -> int:
    if mask.startswith("0x"):
        return bin(int(mask, 16)).count("1")
    try:
        return ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen
    except ValueError:
        return 32


def parse_ifconfig(text: str, ports: dict[str, str] | None = None) -> list[Adapter]:
    """`ifconfig` → adapters. Link = 'status: active' (or RUNNING without a status line, e.g. utun)."""
    ports = ports or {}
    blocks: list[tuple[str, str, list[str]]] = []
    for line in text.splitlines():
        m = re.match(r"^(\S+?):\s+flags=\d+<([^>]*)>", line)
        if m:
            blocks.append((m.group(1), m.group(2), []))
        elif blocks:
            blocks[-1][2].append(line)
    adapters = []
    for name, flags, lines in blocks:
        flag_set = set(flags.split(","))
        status = None
        mac = None
        addrs: list[Address] = []
        for line in lines:
            s = line.strip()
            if s.startswith("status:"):
                status = s.split(":", 1)[1].strip()
            elif s.startswith("ether "):
                mac = s.split()[1].lower()
            elif s.startswith("inet "):
                parts = s.split()
                ip = parts[1]
                prefix = 32
                if "netmask" in parts:
                    prefix = _mask_to_prefix(parts[parts.index("netmask") + 1])
                origin: Origin = "apipa" if ip.startswith("169.254.") else "unknown"
                addrs.append(Address(ip=ip, prefix=prefix, origin=origin))
        up = status == "active" if status is not None else ("UP" in flag_set and "RUNNING" in flag_set)
        kind = _kind(name, ports.get(name))
        if kind == "vpn" and not addrs:
            up = False  # macOS always keeps a few utun interfaces for itself; a real VPN has an IPv4 address
        adapters.append(
            Adapter(
                name=name,
                kind=kind,
                up=up,
                enabled="UP" in flag_set,
                addresses=tuple(addrs),
                mac=mac,
                description=ports.get(name, ""),
            )
        )
    return adapters


def parse_route_get(text: str) -> DefaultRoute | None:
    """`route -n get default` → gateway and interface. 'not in table' when there is no default route."""
    gw = re.search(r"^\s*gateway:\s*(\S+)", text, re.MULTILINE)
    iface = re.search(r"^\s*interface:\s*(\S+)", text, re.MULTILINE)
    if not iface and not gw:
        return None
    gateway = gw.group(1) if gw else None
    if gateway:
        try:
            ipaddress.IPv4Address(gateway)
        except ValueError:
            gateway = None  # e.g. 'link#14' for point-to-point VPN defaults
    return DefaultRoute(gateway=gateway, interface=iface.group(1) if iface else None)


def parse_networksetup_getinfo(text: str) -> Origin:
    """`networksetup -getinfo "<service>"`: first line says how IPv4 is configured."""
    t = text.lower()
    if "dhcp configuration" in t or "bootp configuration" in t:
        return "dhcp"
    if "manual configuration" in t or "manually using dhcp router" in t:
        return "static"
    return "unknown"


def _dbm(value: str) -> float | None:
    m = re.search(r"(-?\d+)\s*dBm", value)
    return float(m.group(1)) if m else None


def parse_airport_json(text: str) -> WifiInfo | None:
    """`system_profiler SPAirPortDataType -json` → the current Wi-Fi connection.

    macOS 14.4+ hides the SSID without Location permission ('<redacted>'), but signal and noise remain.
    """
    try:
        data: Any = json.loads(text)
    except json.JSONDecodeError:
        return None
    entries = data.get("SPAirPortDataType", []) if isinstance(data, dict) else []
    for entry in entries:
        for iface in entry.get("spairport_airport_interfaces", []):
            name = iface.get("_name")
            status = str(iface.get("spairport_status_information", ""))
            current = iface.get("spairport_current_network_information")
            if not current:
                if "connected" in status and "dis" not in status:
                    continue
                return WifiInfo(interface=name, connected=False)
            sig = str(current.get("spairport_signal_noise", ""))
            parts = sig.split("/")
            ssid = current.get("_name")
            return WifiInfo(
                interface=name,
                connected=True,
                ssid=None if ssid in (None, "<redacted>") else str(ssid),
                rssi_dbm=_dbm(parts[0]) if parts else None,
                noise_dbm=_dbm(parts[1]) if len(parts) > 1 else None,
                channel=str(current.get("spairport_network_channel", "")) or None,
            )
    return None


def _scutil_dict(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        m = re.match(r"^\s*(\S+)\s*:\s*(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def parse_scutil_proxy(text: str) -> ProxySettings:
    d = _scutil_dict(text)
    http = (
        f"{d['HTTPProxy']}:{d.get('HTTPPort', '80')}"
        if d.get("HTTPEnable") == "1" and "HTTPProxy" in d
        else None
    )
    https = (
        f"{d['HTTPSProxy']}:{d.get('HTTPSPort', '443')}"
        if d.get("HTTPSEnable") == "1" and "HTTPSProxy" in d
        else None
    )
    pac = d.get("ProxyAutoConfigURLString") if d.get("ProxyAutoConfigEnable") == "1" else None
    return ProxySettings(
        http=http,
        https=https,
        pac_url=pac,
        auto_detect=d.get("ProxyAutoDiscoveryEnable") == "1",
        source="scutil",
    )


def parse_scutil_dns(text: str) -> list[str]:
    """`scutil --dns`: nameservers of the first (default) resolver block."""
    servers: list[str] = []
    in_first = False
    for line in text.splitlines():
        if re.match(r"^resolver #1\b", line.strip()):
            in_first = True
            continue
        if in_first and line.strip().startswith("resolver #"):
            break
        m = re.match(r"^\s*nameserver\[\d+\]\s*:\s*(\S+)", line)
        if in_first and m and m.group(1) not in servers:
            servers.append(m.group(1))
    return servers

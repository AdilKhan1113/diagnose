"""Windows: PowerShell JSON (primary, language-independent) and localised text tools (fallback).

Why PowerShell first: `ipconfig`, `netsh` and `tracert` translate their labels ("Default Gateway" is
"Standardgateway" in German, "Passerelle par défaut" in French). The NetTCPIP cmdlets return objects, and
`ConvertTo-Json` turns them into the same JSON in every language. Enum values arrive as integers in
Windows PowerShell 5.1 and as integers or names in PowerShell 7; both are handled.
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
    Hop,
    Origin,
    ProxySettings,
    WifiInfo,
)

# The PowerShell snippet run by the Windows prober. Read-only cmdlets only.
SNAPSHOT_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "[pscustomobject]@{"
    "adapters=@(Get-NetAdapter | Select-Object Name,InterfaceDescription,Status,MediaConnectionState,"
    "PhysicalMediaType,MacAddress,ifIndex,Virtual,HardwareInterface);"
    "addresses=@(Get-NetIPAddress -AddressFamily IPv4 | Select-Object InterfaceAlias,InterfaceIndex,"
    "IPAddress,PrefixLength,PrefixOrigin,SuffixOrigin,AddressState);"
    "routes=@(Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Select-Object InterfaceAlias,InterfaceIndex,"
    "NextHop,RouteMetric);"
    "dns=@(Get-DnsClientServerAddress -AddressFamily IPv4 | Select-Object InterfaceAlias,ServerAddresses)"
    "} | ConvertTo-Json -Depth 4 -Compress"
)

_PREFIX_ORIGIN = {0: "Other", 1: "Manual", 2: "WellKnown", 3: "Dhcp", 4: "RouterAdvertisement"}
_SUFFIX_ORIGIN = {0: "Other", 1: "Manual", 2: "WellKnown", 3: "Dhcp", 4: "Link", 5: "Random"}
_MEDIA_STATE = {0: "Unknown", 1: "Connected", 2: "Disconnected"}
_ADDRESS_STATE = {0: "Invalid", 1: "Tentative", 2: "Duplicate", 3: "Deprecated", 4: "Preferred"}

VPN_DESCRIPTION = re.compile(
    r"VPN|TAP-Windows|TAP-Win32|WireGuard|Wintun|AnyConnect|Fortinet|FortiClient|PANGP|GlobalProtect|"
    r"Juniper|Pulse Secure|SonicWall|OpenVPN|NordLynx|ProtonVPN|Tailscale|ZeroTier",
    re.IGNORECASE,
)
VIRTUAL_DESCRIPTION = re.compile(
    r"Hyper-V|vEthernet|VirtualBox|VMware|Loopback|Bluetooth|Microsoft Wi-Fi Direct|Kernel Debug|"
    r"WAN Miniport|Teredo|ISATAP|6to4",
    re.IGNORECASE,
)


def _enum(value: Any, names: dict[int, str]) -> str:
    if isinstance(value, int):
        return names.get(value, str(value))
    return str(value) if value is not None else ""


def as_list(value: Any) -> list[dict[str, Any]]:
    """ConvertTo-Json writes a single object instead of a one-element array. Normalise both (and null)."""
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def parse_snapshot_json(text: str) -> dict[str, list[dict[str, Any]]] | None:
    text = text.strip().lstrip("\ufeff")
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    return {k: as_list(data.get(k)) for k in ("adapters", "addresses", "routes", "dns")}


def adapter_kind(a: dict[str, Any]) -> AdapterKind:
    desc = str(a.get("InterfaceDescription", ""))
    name = str(a.get("Name", ""))
    media = str(a.get("PhysicalMediaType", ""))
    if VPN_DESCRIPTION.search(desc) or VPN_DESCRIPTION.search(name):
        return "vpn"
    if "802.11" in media or "Wireless" in media or re.search(r"Wi-?Fi|Wireless|WLAN", desc, re.I):
        return "wifi"
    if a.get("Virtual") is True or VIRTUAL_DESCRIPTION.search(desc) or a.get("HardwareInterface") is False:
        return "virtual"
    if "802.3" in media or "Ethernet" in desc or "GbE" in desc or "Ethernet" in name:
        return "ethernet"
    return "other"


def _origin(addr: dict[str, Any]) -> Origin:
    ip = str(addr.get("IPAddress", ""))
    prefix = _enum(addr.get("PrefixOrigin"), _PREFIX_ORIGIN)
    suffix = _enum(addr.get("SuffixOrigin"), _SUFFIX_ORIGIN)
    if ip.startswith("169.254.") or (prefix == "WellKnown" and suffix == "Link"):
        return "apipa"
    if prefix == "Dhcp":
        return "dhcp"
    if prefix == "Manual":
        return "static"
    return "unknown"


def snapshot_adapters(snap: dict[str, list[dict[str, Any]]]) -> list[Adapter]:
    by_index: dict[int, list[Address]] = {}
    for addr in snap["addresses"]:
        ip = str(addr.get("IPAddress", ""))
        if not ip or ip.startswith("127."):
            continue
        state = _enum(addr.get("AddressState"), _ADDRESS_STATE)
        if state in ("Invalid", "Duplicate"):
            continue  # a duplicate address is unusable; Windows falls back to APIPA
        by_index.setdefault(int(addr.get("InterfaceIndex", -1)), []).append(
            Address(ip=ip, prefix=int(addr.get("PrefixLength", 32)), origin=_origin(addr))
        )
    adapters = []
    for a in snap["adapters"]:
        status = str(a.get("Status", ""))
        media = _enum(a.get("MediaConnectionState"), _MEDIA_STATE)
        up = status == "Up" or media == "Connected"
        adapters.append(
            Adapter(
                name=str(a.get("Name", "")),
                kind=adapter_kind(a),
                up=up,
                enabled=status != "Disabled",
                addresses=tuple(by_index.get(int(a.get("ifIndex", -2)), [])),
                mac=(str(a.get("MacAddress")).replace("-", ":").lower() if a.get("MacAddress") else None),
                description=str(a.get("InterfaceDescription", "")),
            )
        )
    return adapters


def snapshot_route(snap: dict[str, list[dict[str, Any]]]) -> DefaultRoute | None:
    best = None
    for r in snap["routes"]:
        hop = str(r.get("NextHop", ""))
        metric = int(r.get("RouteMetric", 0) or 0)
        route = DefaultRoute(
            gateway=None if hop in ("", "0.0.0.0") else hop,  # noqa: S104 - "no next hop", not a bind address
            interface=str(r.get("InterfaceAlias", "")) or None,
            metric=metric,
        )
        if best is None or route.metric < best.metric:
            best = route
    return best


def snapshot_dns(snap: dict[str, list[dict[str, Any]]], interface: str | None) -> list[str]:
    servers: list[str] = []
    for d in snap["dns"]:
        if interface and d.get("InterfaceAlias") != interface:
            continue
        addrs = d.get("ServerAddresses") or []
        for s in [addrs] if isinstance(addrs, str) else addrs:
            if s not in servers:
                servers.append(str(s))
    return servers


# ---- fallback: route print ----------------------------------------------------------------------------------
# The gateway column can hold several words ("Auf Verbindung"), so match it lazily.
_ROUTE_DEFAULT = re.compile(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(.+?)\s+(\d{1,3}(?:\.\d{1,3}){3})\s+(\d+)\s*$")


def parse_route_print(text: str) -> DefaultRoute | None:
    """`route print -4`: the numeric columns of the active-routes table are the same in every language.

    The gateway column says 'On-link' (translated: 'Auf Verbindung', 'Sur le lien') for on-link routes;
    anything that isn't an IP address is treated as no gateway. The interface column is the local IP.
    """
    best = None
    for line in text.splitlines():
        m = _ROUTE_DEFAULT.match(line)
        if not m:
            continue
        gw: str | None = m.group(1)
        iface_ip, metric = m.group(2), int(m.group(3))
        try:
            ipaddress.IPv4Address(gw)
        except ValueError:
            gw = None
        route = DefaultRoute(gateway=gw, interface=iface_ip, metric=metric)
        if best is None or metric < best.metric:
            best = route
    return best


# ---- fallback: ipconfig /all ---------------------------------------------------------------------------------
# Labels in a few common languages. If none match, the parser still finds IPv4-looking values.
_LABELS = {
    "ipv4": ("IPv4 Address", "IPv4-Adresse", "Adresse IPv4", "Dirección IPv4", "Endereço IPv4", "Indirizzo IPv4"),
    "apipa": ("Autoconfiguration IPv4", "Autokonfiguration IPv4", "Adresse IPv4 de configuration automatique",
              "Dirección IPv4 de configuración automática", "Endereço IPv4 de Configuração Automática"),
    "mask": ("Subnet Mask", "Subnetzmaske", "Masque de sous-réseau", "Máscara de subred", "Máscara de Sub-rede",
             "Subnet mask", "Maschera di sottorete"),
    "gateway": ("Default Gateway", "Standardgateway", "Passerelle par défaut", "Puerta de enlace predeterminada",
                "Gateway Padrão", "Gateway predefinito"),
    "dhcp": ("DHCP Enabled", "DHCP aktiviert", "DHCP activé", "DHCP habilitado", "DHCP Habilitado", "DHCP abilitato"),
    "dns": ("DNS Servers", "DNS-Server", "Serveurs DNS", "Servidores DNS", "Server DNS"),
    "media": ("Media State", "Medienstatus", "Statut du média", "Estado de los medios", "Estado da mídia"),
    "description": ("Description", "Beschreibung", "Descripción", "Descrição", "Descrizione"),
}  # fmt: skip
_YES = ("yes", "ja", "oui", "sí", "si", "sim")
_IPV4_RE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})")


_LABEL_LINE = re.compile(r"\.\s?:|\s:\s|^\s*[^:]+:\s*$")  # "Label . . . : value" in every language


def _label(line: str, key: str) -> bool:
    stripped = line.strip().lower()
    return any(stripped.startswith(lbl.lower()) for lbl in _LABELS[key])


def _value(line: str) -> str:
    m = re.search(r"(?:\.\s?|\s):\s?(.*)$", line)
    return m.group(1).strip() if m else ""


def _first_ipv4(text: str) -> str | None:
    m = _IPV4_RE.search(text)
    return m.group(1) if m else None


def _blocks(text: str) -> list[tuple[str, list[str]]]:
    """Adapter sections: an unindented header ending in ':' followed by indented lines."""
    blocks: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line and not line[0].isspace() and line.rstrip().endswith(":"):
            blocks.append((line.rstrip()[:-1].strip(), []))
        elif blocks:
            blocks[-1][1].append(line)
    return blocks


def _adapter_name(header: str) -> str:
    if " adapter " in header:
        return header.split(" adapter ", 1)[1].strip()
    return re.sub(r"^.*?\b(Adapter|Carte|Adaptador|Scheda)\b\s+", "", header).strip()


def parse_ipconfig_all(text: str) -> tuple[list[Adapter], DefaultRoute | None, list[str]]:
    """Fallback parser for `ipconfig /all`: (adapters, default route, DNS servers of the routed adapter).

    Labels are matched in several languages; values continue on following lines with no label (several
    gateways or DNS servers), which is why continuation lines are tracked.
    """
    adapters: list[Adapter] = []
    routes: list[DefaultRoute] = []
    dns_by_adapter: dict[str, list[str]] = {}
    for header, lines in _blocks(text):
        name = _adapter_name(header)
        ip: str | None = None
        apipa = False
        mask: str | None = None
        gateway: str | None = None
        dhcp: bool | None = None
        disconnected = False
        desc = ""
        dns: list[str] = []
        current: str | None = None  # which multi-value field a continuation line belongs to
        for line in lines:
            if not line.strip():
                continue
            if not _LABEL_LINE.search(line):  # continuation of the previous field
                v4 = _first_ipv4(line)
                if v4 and current == "dns":
                    dns.append(v4)
                elif v4 and current == "gateway" and gateway is None:
                    gateway = v4
                continue
            current = None
            value = _value(line)
            if _label(line, "media"):
                disconnected = True  # this line only appears when the cable or radio is disconnected
            elif _label(line, "description"):
                desc = value
            elif _label(line, "apipa"):
                if (v4 := _first_ipv4(value)) is not None:
                    ip, apipa = v4, True
            elif _label(line, "ipv4"):
                ip = _first_ipv4(value) or ip
            elif _label(line, "mask"):
                mask = _first_ipv4(value)
            elif _label(line, "gateway"):
                current, gateway = "gateway", _first_ipv4(value)
            elif _label(line, "dhcp"):
                dhcp = value.lower().startswith(_YES)
            elif _label(line, "dns"):
                current = "dns"
                if (v4 := _first_ipv4(value)) is not None:
                    dns.append(v4)
        addresses: tuple[Address, ...] = ()
        if ip:
            try:
                prefix = ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen if mask else 24
            except ValueError:
                prefix = 24
            origin: Origin = (
                "apipa" if apipa else "dhcp" if dhcp else "static" if dhcp is False else "unknown"
            )
            addresses = (Address(ip=ip, prefix=prefix, origin=origin),)
        kind = adapter_kind({"InterfaceDescription": desc, "Name": name})
        adapters.append(
            Adapter(name=name, kind=kind, up=not disconnected, addresses=addresses, description=desc)
        )
        if gateway and not disconnected:
            routes.append(DefaultRoute(gateway=gateway, interface=name))
            dns_by_adapter[name] = dns
    route = routes[0] if routes else None
    servers = dns_by_adapter.get(route.interface or "", []) if route else []
    return adapters, route, servers


# ---- Wi-Fi: netsh wlan show interfaces ------------------------------------------------------------------------
_MAC = re.compile(r"\b([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b")
_PERCENT = re.compile(r":\s*(\d{1,3})\s*%")
_RSSI = re.compile(r"^\s*RSSI\s*:\s*(-\d+)", re.IGNORECASE | re.MULTILINE)


def parse_netsh_wlan(text: str) -> WifiInfo | None:
    """`netsh wlan show interfaces` → WifiInfo, using language-independent cues.

    Connected interfaces show a BSSID (a MAC address) and a 'Signal : NN%' line; the percentage is the
    only '%' value in the output. Windows 11 24H2 refuses without location permission and prints a
    message instead: no colon-separated fields → None (the probe reports inconclusive).
    """
    lines = [ln for ln in text.splitlines() if ":" in ln]
    if not lines:
        return None
    iface = None
    for ln in lines:
        key = ln.split(":", 1)[0].strip().lower()
        if key in ("name", "nom", "nombre", "nome"):
            iface = ln.split(":", 1)[1].strip()
            break
    bssid = None
    ssid = None
    for ln in lines:
        key, _, val = ln.partition(":")
        key_l = key.strip().lower()
        if "bssid" in key_l:  # "BSSID" on Windows 10, "AP BSSID" on Windows 11
            m = _MAC.search(ln)
            bssid = m.group(1).lower() if m else None
        elif key_l == "ssid":
            ssid = val.strip() or None
    pct = _PERCENT.search(text)
    rssi = _RSSI.search(text)
    channel = None
    for ln in lines:
        key = ln.split(":", 1)[0].strip().lower()
        if key in ("channel", "kanal", "canal", "canale"):
            channel = ln.split(":", 1)[1].strip()
    if iface is None and bssid is None:
        return None  # "There is no wireless interface on the system." or an error message
    if bssid is None:
        return WifiInfo(interface=iface, connected=False)
    return WifiInfo(
        interface=iface,
        connected=True,
        ssid=ssid,
        bssid=bssid,
        signal_percent=int(pct.group(1)) if pct else None,
        rssi_dbm=float(rssi.group(1)) if rssi else None,
        channel=channel,
    )


# ---- proxy -------------------------------------------------------------------------------------------------
def parse_reg_proxy(text: str) -> ProxySettings:
    """`reg query "HKCU\\...\\Internet Settings"`: value names are never translated."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[1].startswith("REG_"):
            values[parts[0]] = parts[2].strip()
    enabled = values.get("ProxyEnable", "0x0").lower() in ("0x1", "1")
    server = values.get("ProxyServer") if enabled else None
    http = https = None
    if server:
        if "=" in server:  # per-protocol form: http=host:port;https=host:port
            for part in server.split(";"):
                proto, _, addr = part.partition("=")
                if proto.lower() == "http":
                    http = addr
                elif proto.lower() == "https":
                    https = addr
        else:
            http = https = server
    return ProxySettings(http=http, https=https, pac_url=values.get("AutoConfigURL"), source="registry")


def parse_netsh_winhttp(text: str) -> str | None:
    """`netsh winhttp show proxy` → the proxy server, or None for direct access (any language)."""
    for line in text.splitlines():
        if ":" in line and re.search(r"proxy", line, re.I):
            value = line.split(":", 1)[1].strip()
            if re.search(r"[\w.-]+:\d+", value):
                return value
    return None


# ---- tracert ----------------------------------------------------------------------------------------------
_TRACERT = re.compile(r"^\s*(\d+)\s+(.+)$")


def parse_tracert(text: str) -> list[Hop]:
    """`tracert -d`: hop number, three timings ('*' for none), then the address or a timeout message."""
    hops = []
    for line in text.splitlines():
        m = _TRACERT.match(line)
        if not m:
            continue
        rest = m.group(2)
        ips = _IPV4_RE.findall(rest)
        rtt = re.search(r"<?(\d+)\s*ms", rest)
        hops.append(
            Hop(
                index=int(m.group(1)),
                address=ips[-1] if ips else None,
                rtt_ms=float(rtt.group(1)) if rtt else None,
            )
        )
    return hops

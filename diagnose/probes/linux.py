"""Linux hooks: sysfs + iproute2 JSON, with /proc and psutil fallbacks. No root needed."""

from __future__ import annotations

import contextlib
import platform
import statistics
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import psutil

from diagnose.probes.netguard import run_command
from diagnose.probes.parsers import linux as L
from diagnose.probes.parsers.ping import parse_ping_unix
from diagnose.probes.parsers.types import (
    Adapter,
    Address,
    DefaultRoute,
    Hop,
    PingStats,
    ProxySettings,
    WifiInfo,
)
from diagnose.probes.system import SystemProber

SYS_NET = Path("/sys/class/net")
WIFI_SAMPLES = 5
WIFI_SAMPLE_GAP_S = 0.2


def read_sysfs(root: Path = SYS_NET) -> dict[str, dict[str, Any]]:
    snap: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        return snap
    for dev in sorted(root.iterdir()):
        attrs: dict[str, Any] = {}
        for name in ("operstate", "carrier", "type", "address", "uevent"):
            # e.g. carrier can't be read while the interface is administratively down
            with contextlib.suppress(OSError):
                attrs[name] = (dev / name).read_text(encoding="utf-8", errors="replace").strip()
        attrs["wireless"] = (dev / "wireless").exists() or (dev / "phy80211").exists()
        snap[dev.name] = attrs
    return snap


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


class LinuxProber(SystemProber):
    os_family = "linux"

    def read_adapters(self) -> list[Adapter] | None:
        sysfs = L.parse_sysfs_snapshot(read_sysfs())
        if not sysfs:
            return None
        res = run_command(["ip", "-j", "-4", "addr", "show"], timeout=5)
        if res.ok:
            addresses = L.parse_ip_addr_json(res.stdout)
            routes = run_command(["ip", "-j", "-4", "route", "show", "default"], timeout=5)
            if routes.ok:
                addresses = L.mark_dhcp_routes(addresses, routes.stdout)
        else:  # no iproute2: psutil knows addresses but not how they were assigned
            addresses = {}
            for name, addrs in psutil.net_if_addrs().items():
                for a in addrs:
                    if a.family.name == "AF_INET" and a.netmask:
                        prefix = sum(bin(int(x)).count("1") for x in a.netmask.split("."))
                        origin = "apipa" if a.address.startswith("169.254.") else "unknown"
                        addresses.setdefault(name, []).append(Address(a.address, prefix, origin))  # type: ignore[arg-type]
        return L.build_adapters(sysfs, addresses)

    def read_route(self) -> DefaultRoute | None:
        res = run_command(["ip", "-j", "-4", "route", "show", "default"], timeout=5)
        if res.ok:
            return L.parse_ip_route_json(res.stdout)
        return L.parse_proc_net_route(_read("/proc/net/route"))

    def read_dns_servers(self, interface: str | None) -> list[str]:
        servers = L.parse_resolv_conf(_read("/etc/resolv.conf"))
        if servers and all(s.startswith("127.0.0.5") for s in servers):  # systemd-resolved stub
            res = run_command(["resolvectl", "dns"], timeout=5)
            upstream = L.parse_resolvectl_dns(res.stdout) if res.ok else []
            return upstream or servers
        return servers

    def read_wifi(self, adapters: list[Adapter]) -> WifiInfo | None:
        wifi = [a for a in adapters if a.kind == "wifi"]
        if not wifi:
            return None
        iface = next((a for a in wifi if a.up), wifi[0])
        first = self._read_wifi_once(iface)
        if first is None or not first.connected or first.rssi_dbm is None:
            return first
        # The level jumps by several dB from one instant to the next. A single reading near a threshold would
        # say "strong" on one run and "weak" on the next, so take the median of a few.
        levels = [first.rssi_dbm]
        for _ in range(WIFI_SAMPLES - 1):
            time.sleep(WIFI_SAMPLE_GAP_S)
            again = self._read_wifi_once(iface)
            if again is not None and again.rssi_dbm is not None:
                levels.append(again.rssi_dbm)
        return replace(
            first, rssi_dbm=statistics.median(levels), rssi_min_dbm=min(levels), rssi_max_dbm=max(levels)
        )

    @staticmethod
    def _read_wifi_once(iface: Adapter) -> WifiInfo | None:
        res = run_command(["iw", "dev", iface.name, "link"], timeout=5)
        if res.ok and (info := L.parse_iw_link(res.stdout, iface.name)) is not None:
            return info
        levels = L.parse_proc_net_wireless(_read("/proc/net/wireless"))
        if iface.name in levels:
            _quality, level = levels[iface.name]
            return WifiInfo(interface=iface.name, connected=True, rssi_dbm=level)
        res = run_command(
            ["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,BSSID,CHAN,DEVICE", "dev", "wifi"], timeout=8
        )
        if res.ok:
            return L.parse_nmcli_wifi(res.stdout)
        if not iface.up:
            return WifiInfo(interface=iface.name, connected=False)
        return None

    def read_os_proxy(self) -> ProxySettings | None:
        res = run_command(["gsettings", "get", "org.gnome.system.proxy", "mode"], timeout=3)
        if not res.ok:
            return None
        mode = res.stdout.strip().strip("'")
        if mode == "manual":
            host = run_command(["gsettings", "get", "org.gnome.system.proxy.http", "host"], timeout=3)
            port = run_command(["gsettings", "get", "org.gnome.system.proxy.http", "port"], timeout=3)
            server = f"{host.stdout.strip().strip(chr(39))}:{port.stdout.strip()}" if host.ok else "manual"
            return ProxySettings(http=server, https=server, source="gnome")
        if mode == "auto":
            url = run_command(["gsettings", "get", "org.gnome.system.proxy", "autoconfig-url"], timeout=3)
            return ProxySettings(pac_url=url.stdout.strip().strip("'") or "auto", source="gnome")
        return ProxySettings(source="gnome")

    def ping(self, host: str, count: int, timeout_s: float, interval_s: float = 0.2) -> PingStats | None:
        # No -w (deadline): with it, iputils keeps sending until it has `count` replies, not `count` requests.
        argv = ["ping", "-n", "-c", str(count), "-i", f"{interval_s:g}", "-W", f"{timeout_s:g}", host]
        res = run_command(argv, timeout=count * interval_s + timeout_s + 4)
        if res.missing:
            return None
        return parse_ping_unix(res.stdout, expected=count)

    def traceroute(self, host: str) -> list[Hop] | None:
        res = run_command(["traceroute", "-n", "-w", "1", "-q", "1", "-m", "15", host], timeout=40)
        if res.missing or (res.returncode is None and not res.stdout):
            return None
        return L.parse_traceroute(res.stdout)

    def os_details(self) -> dict[str, Any]:
        try:
            name = platform.freedesktop_os_release().get("PRETTY_NAME", "Linux")
        except OSError:
            name = "Linux"
        return {"os": f"{name} (kernel {platform.release()})"}

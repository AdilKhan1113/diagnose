"""Windows hooks: one PowerShell snapshot (language-independent JSON), with ipconfig/route fallbacks.

Nothing here needs administrator rights. Every command is read-only.
"""

from __future__ import annotations

import platform
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from diagnose.probes.netguard import run_command
from diagnose.probes.parsers import windows as W
from diagnose.probes.parsers.ping import parse_ping_windows
from diagnose.probes.parsers.types import Adapter, DefaultRoute, Hop, PingStats, ProxySettings, WifiInfo
from diagnose.probes.system import SystemProber

POWERSHELL = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command"]
INTERNET_SETTINGS = r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"


class WindowsProber(SystemProber):
    os_family = "windows"

    def __init__(self) -> None:
        super().__init__()
        self._fallback: tuple[list[Adapter], DefaultRoute | None, list[str]] | None = None
        self._snap: dict[str, list[dict[str, Any]]] | None = None

    def _snapshot(self) -> dict[str, list[dict[str, Any]]] | None:
        res = run_command([*POWERSHELL, W.SNAPSHOT_SCRIPT], timeout=20)
        snap = W.parse_snapshot_json(res.stdout) if res.ok else None
        self._snap = snap if snap and snap["adapters"] else None
        return self._snap

    def _ipconfig(self) -> tuple[list[Adapter], DefaultRoute | None, list[str]] | None:
        res = run_command(["ipconfig", "/all"], timeout=10)
        if not res.ok:
            return None
        adapters, route, dns = W.parse_ipconfig_all(res.stdout)
        rp = run_command(["route", "print", "-4"], timeout=10)
        if rp.ok and (r2 := W.parse_route_print(rp.stdout)) is not None:
            # route print names the interface by its IP; map it back to the adapter name.
            owner = next((a.name for a in adapters if any(x.ip == r2.interface for x in a.addresses)), None)
            route = DefaultRoute(gateway=r2.gateway, interface=owner or (route.interface if route else None))
        self._fallback = (adapters, route, dns)
        return self._fallback

    def read_adapters(self) -> list[Adapter] | None:
        snap = self._snapshot()
        if snap is not None:
            return W.snapshot_adapters(snap)
        fb = self._ipconfig()
        return fb[0] if fb else None

    def read_route(self) -> DefaultRoute | None:
        if self._snap is not None:
            return W.snapshot_route(self._snap)
        fb = self._fallback or self._ipconfig()
        return fb[1] if fb else None

    def read_dns_servers(self, interface: str | None) -> list[str]:
        if self._snap is not None:
            return W.snapshot_dns(self._snap, interface)
        return self._fallback[2] if self._fallback else []

    def read_wifi(self, adapters: list[Adapter]) -> WifiInfo | None:
        res = run_command(["netsh", "wlan", "show", "interfaces"], timeout=10)
        return W.parse_netsh_wlan(res.stdout) if res.stdout else None

    def read_os_proxy(self) -> ProxySettings | None:
        reg = run_command(["reg", "query", INTERNET_SETTINGS], timeout=5)
        settings = W.parse_reg_proxy(reg.stdout) if reg.ok else ProxySettings(source="registry")
        if settings.configured:
            return settings
        winhttp = run_command(["netsh", "winhttp", "show", "proxy"], timeout=5)
        server = W.parse_netsh_winhttp(winhttp.stdout) if winhttp.ok else None
        if server:
            return ProxySettings(http=server, https=server, source="winhttp")
        return settings

    def ping(self, host: str, count: int, timeout_s: float, interval_s: float = 0.2) -> PingStats | None:
        # Windows ping waits about a second between echoes and has no interval option for normal users.
        argv = ["ping", "-n", str(count), "-w", str(int(timeout_s * 1000)), host]
        res = run_command(argv, timeout=count * (timeout_s + 1) + 5)
        if res.missing:
            return None
        return parse_ping_windows(res.stdout, expected=count)

    def loss_stats(self, host: str) -> PingStats | None:
        """20 echoes in about 5 s: four ping processes of 5 each, side by side."""
        with ThreadPoolExecutor(max_workers=4) as pool:
            parts = list(pool.map(lambda _: self.ping(host, 5, 1.0), range(4)))
        readable = [p for p in parts if p is not None]
        if not readable:
            return None
        total = readable[0]
        for p in readable[1:]:
            total = total.merge(p)
        return total

    def traceroute(self, host: str) -> list[Hop] | None:
        res = run_command(["tracert", "-d", "-h", "15", "-w", "800", host], timeout=60)
        if res.missing:
            return None
        return W.parse_tracert(res.stdout)

    def os_details(self) -> dict[str, Any]:
        return {"os": f"Windows {platform.release()} (build {platform.version()})"}

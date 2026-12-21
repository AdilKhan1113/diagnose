"""macOS hooks: ifconfig, route, networksetup, system_profiler JSON and scutil. No sudo needed."""

from __future__ import annotations

import platform
from dataclasses import replace
from typing import Any

from diagnose.probes.netguard import run_command
from diagnose.probes.parsers import macos as M
from diagnose.probes.parsers.linux import parse_traceroute
from diagnose.probes.parsers.ping import parse_ping_unix
from diagnose.probes.parsers.types import Adapter, DefaultRoute, Hop, PingStats, ProxySettings, WifiInfo
from diagnose.probes.system import SystemProber


class MacProber(SystemProber):
    os_family = "macos"

    def read_adapters(self) -> list[Adapter] | None:
        ports_res = run_command(["networksetup", "-listallhardwareports"], timeout=10)
        ports = M.parse_hardware_ports(ports_res.stdout) if ports_res.ok else {}
        res = run_command(["ifconfig"], timeout=10)
        if not res.ok:
            return None
        adapters = M.parse_ifconfig(res.stdout, ports)
        out = []
        for a in adapters:
            port = ports.get(a.name)
            if port and a.addresses and a.kind in ("wifi", "ethernet"):
                info = run_command(["networksetup", "-getinfo", port], timeout=5)
                origin = M.parse_networksetup_getinfo(info.stdout) if info.ok else "unknown"
                a = replace(
                    a,
                    addresses=tuple(
                        x if x.origin == "apipa" else replace(x, origin=origin) for x in a.addresses
                    ),
                )
            out.append(a)
        return out

    def read_route(self) -> DefaultRoute | None:
        res = run_command(["route", "-n", "get", "default"], timeout=5)
        return M.parse_route_get(res.stdout) if res.ok else None

    def read_dns_servers(self, interface: str | None) -> list[str]:
        res = run_command(["scutil", "--dns"], timeout=5)
        return M.parse_scutil_dns(res.stdout) if res.ok else []

    def read_wifi(self, adapters: list[Adapter]) -> WifiInfo | None:
        res = run_command(["system_profiler", "SPAirPortDataType", "-json"], timeout=20)
        return M.parse_airport_json(res.stdout) if res.ok else None

    def read_os_proxy(self) -> ProxySettings | None:
        res = run_command(["scutil", "--proxy"], timeout=5)
        return M.parse_scutil_proxy(res.stdout) if res.ok else None

    def ping(self, host: str, count: int, timeout_s: float, interval_s: float = 0.2) -> PingStats | None:
        total = int(count * max(interval_s, 0.1) + timeout_s + 1)
        # macOS: -W is the per-reply wait in milliseconds, -t the overall timeout in seconds.
        argv = [
            "ping",
            "-n",
            "-c",
            str(count),
            "-i",
            f"{interval_s:g}",
            "-W",
            str(int(timeout_s * 1000)),
            "-t",
            str(total),
            host,
        ]
        res = run_command(argv, timeout=total + 3)
        if res.missing:
            return None
        return parse_ping_unix(res.stdout, expected=count)

    def traceroute(self, host: str) -> list[Hop] | None:
        res = run_command(["traceroute", "-n", "-w", "1", "-q", "1", "-m", "15", host], timeout=40)
        if res.missing:
            return None
        return parse_traceroute(res.stdout)

    def os_details(self) -> dict[str, Any]:
        return {"os": f"macOS {platform.mac_ver()[0] or platform.release()}"}

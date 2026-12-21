"""`diagnose capture-fixtures`: record the raw output of the read-only commands the probes run.

Used to replace reconstructed test fixtures with real captures from Windows and macOS machines.
Outputs are redacted (IPs, MACs, hostname, Wi-Fi name) before they are written, and nothing is sent anywhere.
"""

from __future__ import annotations

import re
import socket
import sys
from pathlib import Path

from diagnose.config import load_endpoints
from diagnose.probes.netguard import run_command
from diagnose.report.redact import Redactor

COMMANDS: dict[str, list[tuple[str, list[str]]]] = {
    "windows": [
        (
            "ps_snapshot.json",
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command"],
        ),
        ("ipconfig_all.txt", ["ipconfig", "/all"]),
        ("route_print.txt", ["route", "print", "-4"]),
        ("netsh_wlan.txt", ["netsh", "wlan", "show", "interfaces"]),
        ("netsh_winhttp.txt", ["netsh", "winhttp", "show", "proxy"]),
        (
            "reg_proxy.txt",
            ["reg", "query", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings"],
        ),
    ],
    "macos": [
        ("ifconfig.txt", ["ifconfig"]),
        ("hardware_ports.txt", ["networksetup", "-listallhardwareports"]),
        ("route_get_default.txt", ["route", "-n", "get", "default"]),
        ("airport.json", ["system_profiler", "SPAirPortDataType", "-json"]),
        ("scutil_proxy.txt", ["scutil", "--proxy"]),
        ("scutil_dns.txt", ["scutil", "--dns"]),
    ],
    "linux": [
        ("ip_addr.json", ["ip", "-j", "-4", "addr", "show"]),
        ("ip_route_default.json", ["ip", "-j", "-4", "route", "show", "default"]),
        ("resolvectl_dns.txt", ["resolvectl", "dns"]),
        ("nmcli_wifi.txt", ["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,BSSID,CHAN,DEVICE", "dev", "wifi"]),
    ],
}


def _os() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def capture(out: Path) -> list[Path]:
    from diagnose.probes.parsers.windows import SNAPSHOT_SCRIPT

    os_name = _os()
    out.mkdir(parents=True, exist_ok=True)
    secrets = [(socket.gethostname(), "[HOST]")]
    written = []
    for filename, argv in COMMANDS[os_name]:
        if filename == "ps_snapshot.json":
            argv = [*argv, SNAPSHOT_SCRIPT]
        res = run_command(argv, timeout=30)
        if res.missing:
            continue
        text = res.stdout or res.stderr
        for m in re.finditer(r"SSID\s*:\s*(.+)", text):
            secrets.append((m.group(1).strip(), "[SSID]"))
        redactor = Redactor(keep_ips=load_endpoints().well_known_ips(), secrets=secrets)
        path = out / f"{os_name}_{filename}"
        path.write_text(redactor.text(text), encoding="utf-8")
        written.append(path)
    return written

"""Remove personal identifiers from a report while keeping it useful for troubleshooting.

* IPv4 addresses become stable pseudonyms that keep their class: [private-IP-1], [APIPA-IP-1],
  [public-IP-1]. The same address always gets the same token, so "gateway [private-IP-2] doesn't answer"
  still reads correctly. Well-known public endpoints (1.1.1.1, 8.8.8.8) and loopback stay readable.
* IPv6 addresses become [IPv6-n]; MAC addresses become [MAC-n]; the hostname and Wi-Fi network names are
  replaced wherever they appear.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from typing import Any

_IPV4 = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.]*\d)")
_MAC = re.compile(r"\b[0-9A-Fa-f]{2}(?:([:-])[0-9A-Fa-f]{2})(?:\1[0-9A-Fa-f]{2}){4}\b")
# Candidates only: anything hex-and-colons with at least two colons; ipaddress decides what is real.
_IPV6 = re.compile(r"(?<![\w:])([0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7})(%[\w.]+)?(?![\w:])")


class Redactor:
    def __init__(self, keep_ips: Iterable[str] = (), secrets: Iterable[tuple[str, str]] = ()) -> None:
        self.keep_ips = set(keep_ips)
        # (literal, replacement), longest first so "Home-5G-Guest" goes before "Home-5G"
        self.secrets = sorted({(s, r) for s, r in secrets if s and len(s) >= 2}, key=lambda x: -len(x[0]))
        self._tokens: dict[str, str] = {}
        self._counters: dict[str, int] = {}

    def _token(self, kind: str, value: str) -> str:
        key = f"{kind}:{value.lower()}"
        if key not in self._tokens:
            self._counters[kind] = self._counters.get(kind, 0) + 1
            self._tokens[key] = f"[{kind}-{self._counters[kind]}]"
        return self._tokens[key]

    def _ipv4(self, m: re.Match[str]) -> str:
        text = m.group(1)
        try:
            ip = ipaddress.IPv4Address(text)
        except ValueError:
            return text
        if text in self.keep_ips or ip.is_loopback or ip.is_unspecified or text.startswith("255."):
            return text
        if ip in ipaddress.IPv4Network("169.254.0.0/16"):
            kind = "APIPA-IP"
        elif ip.is_private or ip in ipaddress.IPv4Network("100.64.0.0/10"):
            kind = "private-IP"
        else:
            kind = "public-IP"
        return self._token(kind, text)

    def _ipv6(self, m: re.Match[str]) -> str:
        text = m.group(1)
        if text.count(":") < 2:
            return m.group(0)
        try:
            ip = ipaddress.IPv6Address(text)
        except ValueError:
            return m.group(0)
        if ip.is_loopback or ip.is_unspecified:
            return m.group(0)
        return self._token("IPv6", text)

    def text(self, s: str) -> str:
        for literal, replacement in self.secrets:
            # Whole words only: a host called "PC" must not turn "PCIe" into "[HOST]Ie".
            pattern = r"(?<![\w-])" + re.escape(literal) + r"(?![\w-])"
            s = re.sub(pattern, replacement.replace("\\", "\\\\"), s, flags=re.IGNORECASE)
        s = _MAC.sub(lambda m: self._token("MAC", m.group(0).replace("-", ":")), s)
        s = _IPV6.sub(self._ipv6, s)
        return _IPV4.sub(self._ipv4, s)

    def value(self, v: Any) -> Any:
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, dict):
            return {self.text(k) if isinstance(k, str) else k: self.value(x) for k, x in v.items()}
        if isinstance(v, list | tuple):
            return [self.value(x) for x in v]
        return v


def collect_secrets(data: Any) -> list[tuple[str, str]]:
    """Find hostnames and Wi-Fi names anywhere in a report's data."""
    found: list[tuple[str, str]] = []

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                if k == "hostname" and isinstance(x, str):
                    found.append((x, "[HOST]"))
                elif k in ("ssid", "SSID") and isinstance(x, str):
                    found.append((x, "[SSID]"))
                else:
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    walk(data)
    return found

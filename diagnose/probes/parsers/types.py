"""Structured results shared by all parsers and probers."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Literal

Origin = Literal["dhcp", "static", "apipa", "unknown"]
AdapterKind = Literal["ethernet", "wifi", "vpn", "virtual", "loopback", "other"]


@dataclass(frozen=True)
class Address:
    ip: str
    prefix: int
    origin: Origin = "unknown"


@dataclass(frozen=True)
class Adapter:
    name: str
    kind: AdapterKind
    up: bool  # has a link (carrier / associated), not merely enabled
    enabled: bool = True
    addresses: tuple[Address, ...] = ()
    mac: str | None = None
    description: str = ""


@dataclass(frozen=True)
class DefaultRoute:
    gateway: str | None  # None for on-link / point-to-point default routes
    interface: str | None
    metric: int = 0


@dataclass(frozen=True)
class WifiInfo:
    interface: str | None
    connected: bool
    ssid: str | None = None
    bssid: str | None = None
    rssi_dbm: float | None = None
    signal_percent: int | None = None
    channel: str | None = None
    noise_dbm: float | None = None
    rssi_min_dbm: float | None = None  # lowest and highest of several readings, where the OS allows it
    rssi_max_dbm: float | None = None


@dataclass(frozen=True)
class PingStats:
    sent: int
    received: int
    rtts_ms: tuple[float, ...] = ()

    @property
    def loss_pct(self) -> float:
        return 100.0 * (self.sent - self.received) / self.sent if self.sent else 100.0

    @property
    def avg_ms(self) -> float | None:
        return sum(self.rtts_ms) / len(self.rtts_ms) if self.rtts_ms else None

    @property
    def jitter_ms(self) -> float | None:
        """Mean absolute difference between consecutive round-trip times (RFC 3550 style, unsmoothed)."""
        r = self.rtts_ms
        if len(r) < 2:
            return 0.0 if r else None
        return sum(abs(b - a) for a, b in itertools.pairwise(r)) / (len(r) - 1)

    def merge(self, other: PingStats) -> PingStats:
        return PingStats(self.sent + other.sent, self.received + other.received, self.rtts_ms + other.rtts_ms)


@dataclass(frozen=True)
class Hop:
    index: int
    address: str | None  # None when the hop didn't answer
    rtt_ms: float | None = None


@dataclass(frozen=True)
class ProxySettings:
    http: str | None = None
    https: str | None = None
    pac_url: str | None = None
    auto_detect: bool = False
    source: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def configured(self) -> bool:
        return bool(self.http or self.https or self.pac_url)

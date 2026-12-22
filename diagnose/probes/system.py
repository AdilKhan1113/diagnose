"""Tests that run on the real machine. Each test is written once against a few OS hooks.

Subclasses (windows.py, linux.py, macos.py) implement only the hooks: how to list adapters, find the default
route, read Wi-Fi details and proxy settings, ping and traceroute. Everything that decides an outcome lives in
parsers/classify.py, so the same rules apply on every OS.

Nothing here changes any setting. Every request goes through netguard.Guard.
"""

from __future__ import annotations

import os
import platform
import socket
import time
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from diagnose.knowledge.models import OsFamily
from diagnose.probes.base import ProbeContext, ProbeResult, timed
from diagnose.probes.netguard import (
    Guard,
    http_client,
    precheck_name,
    resolve_direct,
    resolve_system,
    tls_error,
)
from diagnose.probes.parsers import classify as C
from diagnose.probes.parsers.types import Adapter, DefaultRoute, Hop, PingStats, ProxySettings, WifiInfo

Outcome = tuple[str, dict[str, Any], str]
PROXY_VARS = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "https_proxy", "http_proxy", "all_proxy")
STATE_TTL_S = 15.0


class SystemProber(ABC):
    os_family: OsFamily

    def __init__(self) -> None:
        self._state: tuple[float, list[Adapter] | None, DefaultRoute | None] | None = None

    # ---- OS hooks ---------------------------------------------------------------------------------------
    @abstractmethod
    def read_adapters(self) -> list[Adapter] | None:
        """All interfaces with kind, link state and IPv4 addresses. None if they can't be read at all."""

    @abstractmethod
    def read_route(self) -> DefaultRoute | None: ...

    @abstractmethod
    def read_dns_servers(self, interface: str | None) -> list[str]: ...

    @abstractmethod
    def read_wifi(self, adapters: list[Adapter]) -> WifiInfo | None: ...

    @abstractmethod
    def read_os_proxy(self) -> ProxySettings | None: ...

    @abstractmethod
    def ping(self, host: str, count: int, timeout_s: float, interval_s: float = 0.2) -> PingStats | None:
        """None when ping can't be run or its output can't be read."""

    @abstractmethod
    def traceroute(self, host: str) -> list[Hop] | None: ...

    def os_details(self) -> dict[str, Any]:
        return {"os": platform.platform()}

    # ---- plumbing ---------------------------------------------------------------------------------------
    def state(self) -> tuple[list[Adapter] | None, DefaultRoute | None]:
        """Adapters and default route, read once and reused for a few seconds by related tests."""
        now = time.monotonic()
        if self._state is None or now - self._state[0] > STATE_TTL_S:
            self._state = (now, self.read_adapters(), self.read_route())
        return self._state[1], self._state[2]

    def _guard(self, ctx: ProbeContext) -> Guard:
        guard = Guard(ctx.endpoints, ctx.target)
        _, route = self.state()
        if route and route.gateway:
            guard.allow_gateway(route.gateway)
        return guard

    def run(self, test_id: str, ctx: ProbeContext) -> ProbeResult:
        fn = getattr(self, f"t_{test_id}", None)
        if fn is None:
            return ProbeResult(test_id=test_id, outcome="inconclusive", duration=0.0, error="no such probe")
        guard = self._guard(ctx)
        return timed(test_id, lambda c: fn(c, guard), ctx)

    def platform_info(self) -> dict[str, Any]:
        adapters, route = self.state()
        active = C.active_adapter(adapters or [], route)
        info: dict[str, Any] = {
            "os_family": self.os_family,
            "backend": "live",
            "hostname": socket.gethostname(),
            "python": platform.python_version(),
            **self.os_details(),
            "adapters": [
                {
                    "name": a.name,
                    "kind": a.kind,
                    "up": a.up,
                    "mac": a.mac,
                    "ipv4": [f"{x.ip}/{x.prefix}" for x in a.addresses],
                }
                for a in (adapters or [])
                if a.kind != "loopback"
            ],
            "active_adapter": active.name if active else None,
            "default_gateway": route.gateway if route else None,
        }
        try:
            info["dns_servers"] = self.read_dns_servers(active.name if active else None)
        except Exception:  # informational only
            info["dns_servers"] = []
        return info

    # ---- layer 1/2 ----------------------------------------------------------------------------------------
    def t_link_status(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        adapters, route = self.state()
        outcome = C.classify_link(adapters, route)
        phys = C.physical(adapters or [])
        up = [a.name for a in C.linked_adapters(adapters or [], route)]
        raw = {"physical_up": up, "physical_down": [a.name for a in phys if not a.up]}
        if outcome == "up":
            return outcome, raw, f"Link up on {', '.join(up)}"
        if outcome == "down":
            return (
                outcome,
                raw,
                "No physical or Wi-Fi adapter has a link" if phys else "No network adapter found",
            )
        return outcome, raw, "Could not read the adapter list"

    def t_wifi_signal(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        adapters, route = self.state()
        wifi = self.read_wifi(adapters) if adapters and any(a.kind == "wifi" for a in adapters) else None
        outcome = C.classify_wifi(adapters, route, wifi)
        raw: dict[str, Any] = {}
        if wifi:
            raw = {k: v for k, v in vars(wifi).items() if v is not None}
        if outcome in ("strong", "weak", "very_weak"):
            assert wifi is not None
            rssi = wifi.rssi_dbm if wifi.rssi_dbm is not None else C.percent_to_dbm(wifi.signal_percent or 0)
            pct = f"{wifi.signal_percent}%, " if wifi.signal_percent is not None else ""
            name = f"'{wifi.ssid}'" if wifi.ssid else "the network"
            low, high = wifi.rssi_min_dbm, wifi.rssi_max_dbm
            spread = f", varying from {low:.0f} to {high:.0f}" if low and high and high - low >= 3 else ""
            return (
                outcome,
                raw,
                f"Connected to {name}, signal {pct}{rssi:.0f} dBm{spread} ({outcome.replace('_', ' ')})",
            )
        summaries = {
            "disconnected": "Wi-Fi adapter present but not connected to a network",
            "not_wifi": "Not using Wi-Fi (wired connection, or no Wi-Fi adapter)",
            "inconclusive": "Wi-Fi details could not be read (permission or missing tool)",
        }
        return outcome, raw, summaries[outcome]

    # ---- layer 3 ------------------------------------------------------------------------------------------
    def t_ip_config(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        adapters, route = self.state()
        if adapters is None:
            return "inconclusive", {}, "Could not read adapter addresses"
        active, tunnelled = C.lan_adapter(adapters, route)
        addr = C.ipv4_of(active)
        gateway = route.gateway if route else None
        outcome = C.classify_ip(addr, gateway, gateway_known=not tunnelled)
        raw: dict[str, Any] = {"interface": active.name if active else None, "gateway": gateway}
        if tunnelled:
            raw["vpn_default_route"] = True
        if addr:
            raw.update({"address": addr.ip, "prefix": addr.prefix, "origin": addr.origin})
        if outcome == "none":
            return outcome, raw, f"No IPv4 address on {raw['interface'] or 'any adapter'}"
        assert addr is not None
        desc = {
            "apipa": "Self-assigned address (no DHCP answer)",
            "dhcp_ok": "Address from DHCP" if addr.origin == "dhcp" else "Address",
            "static_ok": "Static address",
            "static_suspect": "Static address with a problem",
        }[outcome]
        no_gw = ", default route through a VPN" if tunnelled else ", no default gateway"
        gw = f", gateway {gateway}" if gateway else no_gw
        return outcome, raw, f"{desc}: {addr.ip}/{addr.prefix}{gw}"

    def t_subnet_sanity(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        adapters, route = self.state()
        addr = C.ipv4_of(C.lan_adapter(adapters or [], route)[0])
        gateway = route.gateway if route else None
        outcome = C.classify_subnet(addr, gateway)
        raw = {
            "address": addr.ip if addr else None,
            "prefix": addr.prefix if addr else None,
            "gateway": gateway,
        }
        if outcome == "inconclusive":
            return outcome, raw, "Nothing to compare (no address or no gateway)"
        net = f"{addr.ip}/{addr.prefix}" if addr else "?"
        if outcome == "ok":
            return outcome, raw, f"Gateway {gateway} is inside {net}"
        return outcome, raw, f"Gateway {gateway} is OUTSIDE the adapter's subnet {net}"

    def _ping_many(self, hosts: list[str], count: int, timeout_s: float) -> dict[str, PingStats | None]:
        with ThreadPoolExecutor(max_workers=max(1, len(hosts))) as pool:
            futures = {h: pool.submit(self.ping, h, count, timeout_s) for h in hosts}
            return {h: f.result() for h, f in futures.items()}

    @staticmethod
    def _stats_raw(s: PingStats | None) -> dict[str, Any]:
        if s is None:
            return {"error": "no readable ping output"}
        out: dict[str, Any] = {"sent": s.sent, "received": s.received, "loss_pct": round(s.loss_pct, 1)}
        if s.avg_ms is not None:
            out["avg_ms"] = round(s.avg_ms, 1)
        return out

    def t_ping_gateway(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        _, route = self.state()
        if route is None:
            return "fail", {"gateway": None}, "No default gateway configured"
        if route.gateway is None:  # a VPN or point-to-point link: there is no router address to ping
            return "inconclusive", {"gateway": None}, "The default route has no router address (VPN tunnel)"
        gw = guard.check(route.gateway)
        stats = self.ping(gw, 3, 1.0)
        outcome = C.classify_reachable([stats])
        raw = {"host": gw, **self._stats_raw(stats)}
        if stats is None:
            return outcome, raw, "Ping could not be run"
        avg = f", average {stats.avg_ms:.0f} ms" if stats.avg_ms is not None else ""
        return outcome, raw, f"{stats.received}/{stats.sent} replies from {gw}{avg}"

    def t_ping_public_ip(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        hosts = [guard.check(h) for h in ctx.endpoints.public_ips[:2]]
        results = self._ping_many(hosts, 3, 1.0)
        outcome = C.classify_reachable(list(results.values()))
        raw = {h: self._stats_raw(s) for h, s in results.items()}
        got = sum(s.received for s in results.values() if s)
        sent = sum(s.sent for s in results.values() if s)
        if outcome == "inconclusive":
            return outcome, raw, "Ping could not be run"
        return outcome, raw, f"{got}/{sent} replies from {' and '.join(hosts)}"

    def loss_stats(self, host: str) -> PingStats | None:
        """20 pings for loss/latency. Overridden on Windows, whose ping can't go faster than 1 per second."""
        return self.ping(host, 20, 1.0, interval_s=0.2)

    def t_loss_latency(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        host = guard.check(ctx.endpoints.public_ips[0])
        stats = self.loss_stats(host)
        outcome = C.classify_quality(stats)
        raw = {"host": host, **self._stats_raw(stats)}
        if stats and stats.jitter_ms is not None:
            raw["jitter_ms"] = round(stats.jitter_ms, 1)
        if stats is None or stats.received == 0:
            return outcome, raw, "No replies to measure (no path, or ICMP blocked)"
        return (
            outcome,
            raw,
            f"{stats.loss_pct:.0f}% loss, average {stats.avg_ms or 0:.0f} ms, jitter {stats.jitter_ms or 0:.0f} ms",
        )

    def t_traceroute_locate(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        target = guard.check(ctx.endpoints.traceroute_target)
        hops = self.traceroute(target)
        if hops is None:
            return "inconclusive", {}, "Traceroute could not be run"
        outcome = C.classify_trace(hops, target)
        raw = {"target": target, "hops": [[h.index, h.address, h.rtt_ms] for h in hops]}
        last = next((h for h in reversed(hops) if h.address), None)
        where = f"last reply from hop {last.index} ({last.address})" if last else "no hop replied"
        return outcome, raw, f"Path to {target}: {where} → {outcome}"

    # ---- DNS ------------------------------------------------------------------------------------------------
    def t_dns_system(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        attempts: dict[str, Any] = {}
        best: str | None = None
        for name in ctx.endpoints.dns_names[:2]:
            start = time.perf_counter()
            try:
                addrs = resolve_system(guard, name, ctx.timeout_s)
            except Exception as exc:
                attempts[name] = {"error": f"{type(exc).__name__}: {exc}"}
                continue
            took = time.perf_counter() - start
            attempts[name] = {"addresses": addrs[:4], "ms": round(took * 1000)}
            if took <= C.DNS_SLOW_S:
                return "ok", attempts, f"{name} resolved in {took * 1000:.0f} ms"
            best = f"{name} resolved slowly ({took:.1f} s)"
        if best:
            return "slow", attempts, best
        return "fail", attempts, "Name lookups through the system resolver failed"

    def t_dns_direct(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        name = ctx.endpoints.dns_names[0]
        attempts: dict[str, Any] = {}
        for resolver in ctx.endpoints.public_resolvers[:2]:
            start = time.perf_counter()
            try:
                addrs = resolve_direct(guard, name, resolver, timeout=2.0)
            except Exception as exc:
                attempts[resolver] = f"{type(exc).__name__}"
                continue
            ms = (time.perf_counter() - start) * 1000
            attempts[resolver] = {"addresses": addrs[:4], "ms": round(ms)}
            return "ok", attempts, f"{resolver} answered {name} in {ms:.0f} ms"
        return "fail", attempts, f"No answer from {' or '.join(ctx.endpoints.public_resolvers[:2])}"

    # ---- HTTP -------------------------------------------------------------------------------------------------
    def t_captive_check(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        results: list[dict[str, Any]] = []
        with http_client(ctx.endpoints, ctx.timeout_s) as client:
            for check in ctx.endpoints.connectivity_checks[:2]:
                entry: dict[str, Any] = {"url": check.url}
                try:
                    resp = _get(client, guard, check.url, ctx)
                except httpx.HTTPError as exc:
                    entry["error"] = type(exc).__name__
                    results.append(entry)
                    continue
                entry["status"] = resp.status_code
                body = resp.text.strip()
                clean = resp.status_code == check.expect_status and (
                    check.expect_body is None or body == check.expect_body.strip()
                )
                if not clean:
                    if "location" in resp.headers:
                        entry["location"] = resp.headers["location"][:200]
                    entry["body_start"] = body[:80]
                entry["clean"] = clean
                results.append(entry)
                if clean:
                    return "clean", {"checks": results}, f"{check.url} returned the expected response"
        redirected = [r for r in results if "status" in r]
        if redirected:
            r = redirected[0]
            where = f" to {r['location']}" if "location" in r else ""
            return "redirected", {"checks": results}, f"Unexpected HTTP {r['status']} response{where}"
        return "fail", {"checks": results}, "No response from the connectivity-check servers"

    def t_https_check(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        results: list[dict[str, Any]] = []
        tls_reason = None
        with http_client(ctx.endpoints, ctx.timeout_s) as client:
            for url in ctx.endpoints.https_urls[:2]:
                try:
                    resp = _get(client, guard, url, ctx)
                except httpx.HTTPError as exc:
                    reason = tls_error(exc)
                    results.append({"url": url, "error": reason or type(exc).__name__})
                    tls_reason = tls_reason or reason
                    continue
                results.append({"url": url, "status": resp.status_code, "http_version": resp.http_version})
                return (
                    "ok",
                    {"checks": results},
                    f"Secure connection to {url} works (HTTP {resp.status_code})",
                )
        if tls_reason:
            return "tls_error", {"checks": results}, f"Certificate or TLS error: {tls_reason}"
        return "fail", {"checks": results}, "Could not open a secure connection"

    def t_clock_check(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        with http_client(ctx.endpoints, ctx.timeout_s) as client:
            for url in ctx.endpoints.clock_urls[:2]:
                t0 = time.time()
                try:
                    resp = _get(client, guard, url, ctx)
                except httpx.HTTPError:
                    continue
                t1 = time.time()
                date = resp.headers.get("date")
                if not date:
                    continue
                try:
                    server = parsedate_to_datetime(date).timestamp()
                except (TypeError, ValueError):
                    continue
                skew = (t0 + t1) / 2 - server  # positive: local clock is ahead
                raw = {"url": url, "server_date": date, "skew_s": round(skew, 1)}
                if abs(skew) > C.CLOCK_SKEW_S:
                    direction = "ahead of" if skew > 0 else "behind"
                    return "skewed", raw, f"System clock is {_human(abs(skew))} {direction} real time"
                return "ok", raw, f"System clock is within {max(abs(skew), 1):.0f} s of the server's time"
        return "inconclusive", {}, "No server answered, so the clock could not be compared"

    def t_proxy_check(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        env = {k: _mask_credentials(v) for k in PROXY_VARS if (v := os.environ.get(k))}
        try:
            os_proxy = self.read_os_proxy()
        except Exception:
            os_proxy = None
        adapters, route = self.state()
        vpns = [a.name for a in (adapters or []) if a.kind == "vpn" and a.up]
        via_vpn = bool(route and route.interface in vpns)
        raw: dict[str, Any] = {
            "env_proxies": env,
            "os_proxy": (
                {k: v for k, v in vars(os_proxy).items() if v not in (None, "", {}, False)}
                if os_proxy and os_proxy.configured
                else None
            ),
            "vpn_adapters": vpns,
            "default_route_via_vpn": via_vpn,
        }
        if env or (os_proxy and os_proxy.configured):
            where = (
                "environment variables" if env else f"system settings ({os_proxy.source if os_proxy else ''})"
            )
            return "proxy_set", raw, f"A proxy is configured in {where}"
        if vpns:
            return "vpn_active", raw, f"VPN-like adapter active: {', '.join(vpns)}"
        return "none", raw, "No proxy configured, no VPN adapter active"

    def t_target_site(self, ctx: ProbeContext, guard: Guard) -> Outcome:
        if not guard.target_url:
            return "not_applicable", {}, "No site was named"
        url = guard.target_url
        attempts: list[dict[str, Any]] = []
        candidates = [url]
        if url.startswith("https://") and ctx.target and "://" not in ctx.target:
            candidates.append("http://" + url[len("https://") :])
        with http_client(ctx.endpoints, ctx.timeout_s) as client:
            for u in candidates:
                try:
                    resp = _get(client, guard, u, ctx)
                except httpx.HTTPError as exc:
                    reason = tls_error(exc)
                    attempts.append({"url": u, "error": reason or type(exc).__name__})
                    if reason:
                        break  # a TLS failure is an answer, not a reason to try plain HTTP
                    continue
                attempts.append({"url": u, "status": resp.status_code})
                if resp.status_code < 500:
                    return (
                        "ok",
                        {"attempts": attempts},
                        f"{guard.target_host} answered (HTTP {resp.status_code})",
                    )
                return (
                    "fail",
                    {"attempts": attempts},
                    f"{guard.target_host} returned a server error (HTTP {resp.status_code})",
                )
        return (
            "fail",
            {"attempts": attempts},
            f"{guard.target_host} did not respond: {attempts[-1].get('error')}",
        )


def _get(client: httpx.Client, guard: Guard, url: str, ctx: ProbeContext) -> httpx.Response:
    """GET through the allow-list, resolving the host first with a hard timeout (see precheck_name)."""
    guard.check_url(url)
    precheck_name(guard, url, ctx.timeout_s)
    return client.get(url)


def _human(seconds: float) -> str:
    if seconds >= 86400 * 2:
        return f"{seconds / 86400:.1f} days"
    if seconds >= 7200:
        return f"{seconds / 3600:.1f} hours"
    return f"{seconds / 60:.0f} minutes"


def _mask_credentials(proxy: str) -> str:
    """http://user:secret@host:3128 → http://***@host:3128 (reports must never carry passwords)."""
    if "@" in proxy:
        scheme, _, rest = proxy.rpartition("://")
        return (scheme + "://" if scheme else "") + "***@" + rest.split("@", 1)[1]
    return proxy

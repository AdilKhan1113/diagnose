"""Every network request and every command goes through here.

* `Guard` refuses any destination that isn't in config/endpoints.yaml, the user's own default gateway,
  or the one site the user named. Nothing else is ever contacted.
* `run_command` runs a fixed argument list with a timeout. It never uses a shell (no `shell=True`, no
  string commands), so no input can be interpreted as shell syntax.
"""

from __future__ import annotations

import ipaddress
import locale
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit

import certifi
import dns.message
import dns.query
import dns.rdatatype
import httpx

from diagnose import __version__
from diagnose.config import Endpoints

USER_AGENT = f"Diagnose/{__version__} (network troubleshooting)"


# Windows opens a console window for every command started by a windowed app. This flag stops that.
NO_WINDOW: int = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class DisallowedEndpointError(PermissionError):
    """A probe tried to contact something outside the allow-list. This is a bug, never a user error."""


def normalise_target(target: str) -> tuple[str, str]:
    """User input like 'example.com', 'https://example.com/page' or 'example.com:8443' → (url, host)."""
    t = target.strip()
    if "://" not in t:
        t = "https://" + t
    parts = urlsplit(t)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"not a website address: {target!r}")
    host = parts.hostname.lower()
    path = parts.path or "/"
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}{path}", host


class Guard:
    def __init__(self, endpoints: Endpoints, target: str | None = None) -> None:
        self._allowed = set(endpoints.allowed_hosts())
        self.target_url: str | None = None
        self.target_host: str | None = None
        if target:
            self.target_url, self.target_host = normalise_target(target)
            self._allowed.add(self.target_host)
        self.gateway: str | None = None

    def allow_gateway(self, gateway: str) -> None:
        """The user's own default gateway may be pinged. Only private (LAN) addresses qualify."""
        try:
            ip = ipaddress.ip_address(gateway)
        except ValueError:
            return
        if ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10"):
            self.gateway = gateway
            self._allowed.add(gateway)

    def check(self, host: str) -> str:
        h = host.lower().strip("[]")
        if h not in self._allowed:
            raise DisallowedEndpointError(f"refusing to contact {host!r}: not in the endpoint allow-list")
        return h

    def check_url(self, url: str) -> str:
        host = urlsplit(url).hostname or ""
        self.check(host)
        return url

    @property
    def allowed(self) -> frozenset[str]:
        return frozenset(self._allowed)


# ---- HTTP ---------------------------------------------------------------------------------------------------
@lru_cache(maxsize=4)
def ssl_context(extra_ca: str | None) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=certifi.where())
    if extra_ca:
        ctx.load_verify_locations(cafile=extra_ca)
    return ctx


def http_client(endpoints: Endpoints, timeout: float) -> httpx.Client:
    """No redirects are followed (a redirect IS the captive-portal signal) and proxies from the
    environment are honoured, so the tests see what the user's own apps see."""
    return httpx.Client(
        follow_redirects=False,
        timeout=httpx.Timeout(timeout, connect=min(timeout, 4.0)),
        verify=ssl_context(endpoints.ca_bundle),
        trust_env=True,
        headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"},
    )


def tls_error(exc: BaseException) -> str | None:
    """If an httpx error was caused by TLS (certificate or handshake), return a short reason."""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ssl.SSLCertVerificationError):
            return cur.verify_message or "certificate verification failed"
        if isinstance(cur, ssl.SSLError):
            return getattr(cur, "reason", None) or str(cur) or "TLS handshake failed"
        cur = cur.__cause__ or cur.__context__
    text = str(exc)
    if "CERTIFICATE_VERIFY_FAILED" in text or ("SSL" in text and "handshake" in text.lower()):
        return text
    return None


# ---- DNS ----------------------------------------------------------------------------------------------------
_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="diagnose-dns")


# Recent lookup results, so a dead resolver costs one timeout per name rather than one per HTTP request.
_recent: dict[str, tuple[float, list[str] | BaseException]] = {}
RECENT_TTL_S = 20.0


def resolve_system(guard: Guard, name: str, timeout: float) -> list[str]:
    """Resolve with the operating system's resolver (getaddrinfo), with a hard timeout."""
    guard.check(name)
    future = _pool.submit(socket.getaddrinfo, name, 443, socket.AF_INET, socket.SOCK_STREAM)
    try:
        infos = future.result(timeout=timeout)
    except FutureTimeout as exc:
        err = TimeoutError(f"lookup of {name} timed out after {timeout:.0f} s")
        _recent[name] = (time.monotonic(), err)
        raise err from exc
    except OSError as exc:
        _recent[name] = (time.monotonic(), exc)
        raise
    addrs = sorted({str(i[4][0]) for i in infos})
    _recent[name] = (time.monotonic(), addrs)
    return addrs


def proxy_for(url: str) -> str | None:
    """The proxy httpx will use for `url` from the environment (HTTP_PROXY, HTTPS_PROXY, ALL_PROXY)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    proxies = urllib.request.getproxies_environment()  # lowercase variables win, as in curl and httpx
    for entry in (proxies.get("no") or "").split(","):
        entry = entry.strip().lower().lstrip(".")
        if entry == "*" or (entry and (host == entry or host.endswith("." + entry))):
            return None
    return proxies.get(parts.scheme) or proxies.get("all")


def precheck_name(guard: Guard, url: str, timeout: float) -> None:
    """Before an HTTP request, resolve its host with a hard timeout.

    httpx's timeouts don't cover the OS resolver, which can block for 10 s or more per name when DNS is
    dead. When a proxy will handle the request, the proxy resolves the name, so there's nothing to check.
    A failed lookup in the last few seconds is reused instead of waiting for it again.
    """
    host = urlsplit(url).hostname or ""
    if proxy_for(url) or _is_ip(host):
        return
    recent = _recent.get(host)
    if recent and time.monotonic() - recent[0] < RECENT_TTL_S:
        if isinstance(recent[1], BaseException):
            raise httpx.ConnectError(f"name lookup failed for {host}: {recent[1]}")
        return
    try:
        resolve_system(guard, host, timeout)
    except (OSError, TimeoutError) as exc:
        raise httpx.ConnectError(f"name lookup failed for {host}: {exc}") from exc


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def resolve_direct(guard: Guard, name: str, resolver: str, timeout: float) -> list[str]:
    """Send one A query straight to `resolver` over UDP, bypassing the system's DNS settings."""
    guard.check(name)
    guard.check(resolver)
    query = dns.message.make_query(name, dns.rdatatype.A)
    response = dns.query.udp(query, resolver, timeout=timeout)
    return sorted({str(rr) for rrset in response.answer for rr in rrset if rrset.rdtype == dns.rdatatype.A})


# ---- commands -----------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class CommandResult:
    argv: tuple[str, ...]
    returncode: int | None  # None: the tool is missing or timed out
    stdout: str
    stderr: str
    missing: bool = False
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def _decode(data: bytes) -> str:
    if not data:
        return ""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if sys.platform == "win32":  # console tools write in the OEM code page (cp437, cp850, ...)
        try:
            return data.decode("oem", errors="replace")
        except LookupError:  # pragma: no cover
            pass
    return data.decode(locale.getpreferredencoding(False) or "latin-1", errors="replace")


def run_command(argv: Sequence[str], timeout: float = 10.0) -> CommandResult:
    """Run a read-only system tool with a fixed argument list. Never raises for a missing tool."""
    args = tuple(argv)
    if not args or not all(isinstance(a, str) for a in args):
        raise ValueError("argv must be a non-empty list of strings")
    exe = shutil.which(args[0])
    if exe is None:
        return CommandResult(args, None, "", f"{args[0]}: not found", missing=True)
    env = dict(os.environ)
    if sys.platform != "win32":
        env["LC_ALL"] = "C"  # English, stable output from ping, ip, ifconfig, traceroute
    try:
        proc = subprocess.run(
            [exe, *args[1:]],
            capture_output=True,
            timeout=timeout,
            env=env,
            stdin=subprocess.DEVNULL,
            check=False,
            creationflags=NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, bytes) else b""
        return CommandResult(args, None, _decode(out), "timed out", timed_out=True)
    except OSError as exc:
        return CommandResult(args, None, "", str(exc), missing=True)
    return CommandResult(args, proc.returncode, _decode(proc.stdout), _decode(proc.stderr))

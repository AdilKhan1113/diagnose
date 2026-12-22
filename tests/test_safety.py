"""Safety: no shell, no admin, read-only commands, and no destination outside the allow-list."""

from __future__ import annotations

import ast
import ssl
import sys
from pathlib import Path

import httpx
import pytest

from diagnose.config import load_endpoints
from diagnose.probes import netguard
from diagnose.probes.netguard import (
    DisallowedEndpointError,
    Guard,
    normalise_target,
    run_command,
    tls_error,
)

PKG = Path(__file__).resolve().parents[1] / "diagnose"
LAB = Path(__file__).resolve().parents[1] / "lab"


def _python_files() -> list[Path]:
    return sorted(PKG.rglob("*.py")) + sorted(LAB.rglob("*.py"))


@pytest.mark.parametrize("path", _python_files(), ids=lambda p: str(p.relative_to(p.parents[1])))
def test_no_shell_true_and_no_os_system(path: Path):
    """Static check: subprocess is never called with shell=True; os.system/os.popen are never used."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "shell":
                    assert isinstance(kw.value, ast.Constant) and kw.value.value is False, (
                        f"{path}:{node.lineno}: shell= must be literally False (or absent)"
                    )
            func = node.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                assert (func.value.id, func.attr) not in {("os", "system"), ("os", "popen")}, (
                    f"{path}:{node.lineno}: os.{func.attr} runs a shell"
                )


@pytest.mark.parametrize(
    "path", [*_python_files(), *sorted(Path(__file__).parent.glob("*.py"))], ids=lambda p: p.name
)
def test_text_files_always_name_their_encoding(path: Path):
    """Without encoding=, Windows reads and writes cp1252, which breaks on the first arrow or umlaut."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", None) in ("read_text", "write_text"):
            assert any(kw.arg == "encoding" for kw in node.keywords), (
                f"{path}:{node.lineno}: name the encoding"
            )


READ_ONLY_TOOLS = {
    "ip", "ping", "traceroute", "iw", "nmcli", "resolvectl", "gsettings",  # Linux
    "powershell", "ipconfig", "route", "netsh", "reg", "tracert",  # Windows
    "ifconfig", "networksetup", "system_profiler", "scutil",  # macOS
}  # fmt: skip
FORBIDDEN_ARGS = {
    "/release",
    "/renew",
    "/flushdns",
    "set",
    "add",
    "delete",
    "del",
    "-setdhcp",
    "flush",
    "down",
    "up",
}


def test_probe_commands_are_read_only():
    """Every command literal in the probers names a known read-only tool and no modifying sub-command."""
    for name in ("linux.py", "windows.py", "macos.py"):
        tree = ast.parse((PKG / "probes" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "run_command":
                arg = node.args[0]
                if isinstance(arg, ast.List) and arg.elts and isinstance(arg.elts[0], ast.Constant):
                    words = [e.value for e in arg.elts if isinstance(e, ast.Constant)]
                    assert words[0] in READ_ONLY_TOOLS, f"{name}: unexpected tool {words[0]!r}"
                    if words[0] != "route" or "print" in words or "get" in words:
                        assert not (set(words[1:]) & FORBIDDEN_ARGS), f"{name}: modifying command {words}"
    from diagnose.probes.parsers.windows import SNAPSHOT_SCRIPT

    for verb in ("Set-", "New-", "Remove-", "Enable-", "Disable-", "Restart-", "Invoke-Expression"):
        assert verb not in SNAPSHOT_SCRIPT


# ---- Guard ------------------------------------------------------------------------------------------------------
def test_guard_allows_only_listed_hosts():
    eps = load_endpoints()
    g = Guard(eps, target="https://Shop.Example/cart")
    assert g.target_host == "shop.example" and g.target_url == "https://shop.example/cart"
    for host in ("1.1.1.1", "8.8.8.8", "www.wikipedia.org", "connectivitycheck.gstatic.com", "shop.example"):
        assert g.check(host)
    with pytest.raises(DisallowedEndpointError):
        g.check("evil.example")
    with pytest.raises(DisallowedEndpointError):
        g.check_url("http://192.168.1.7/admin")
    g.allow_gateway("192.168.1.1")
    assert g.check("192.168.1.1") == "192.168.1.1"
    g.allow_gateway("9.9.9.9")  # a public "gateway" is not the user's LAN: refuse it
    with pytest.raises(DisallowedEndpointError):
        g.check("9.9.9.9")
    g.allow_gateway("not-an-ip")
    assert "not-an-ip" not in g.allowed


@pytest.mark.parametrize(
    ("raw", "url", "host"),
    [
        ("example.com", "https://example.com/", "example.com"),
        ("http://example.com:8080/x", "http://example.com:8080/x", "example.com"),
        ("  EXAMPLE.com  ", "https://example.com/", "example.com"),
    ],
)
def test_normalise_target(raw, url, host):
    assert normalise_target(raw) == (url, host)


@pytest.mark.parametrize("bad", ["ftp://example.com", "https://", "javascript:alert(1)"])
def test_normalise_target_rejects(bad):
    with pytest.raises(ValueError):
        normalise_target(bad)


# ---- run_command ------------------------------------------------------------------------------------------
def test_run_command_basics(monkeypatch):
    monkeypatch.setenv("PYTHONIOENCODING", "utf-8")  # Windows children would otherwise print in cp1252
    ok = run_command([sys.executable, "-c", "print('héllo')"])
    assert ok.ok and ok.stdout.strip() == "héllo"
    missing = run_command(["definitely-not-a-real-tool-xyz"])
    assert missing.missing and not missing.ok and missing.returncode is None
    slow = run_command([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.3)
    assert slow.timed_out and not slow.ok
    # Arguments are passed verbatim, never interpreted by a shell.
    literal = run_command([sys.executable, "-c", "import sys; print(sys.argv[1])", "$(echo pwned); ls"])
    assert literal.stdout.strip() == "$(echo pwned); ls"
    with pytest.raises(ValueError):
        run_command([])


def test_decode_handles_bom_and_legacy_bytes():
    assert netguard._decode(b"\xef\xbb\xbfabc") == "abc"
    assert netguard._decode(b"") == ""
    assert "Zeit" in netguard._decode("Zeitüberschreitung".encode("cp850"))


def test_tls_error_detection():
    inner = ssl.SSLCertVerificationError(1, "certificate verify failed")
    inner.verify_message = "certificate is not yet valid"
    outer = httpx.ConnectError("boom")
    outer.__cause__ = inner
    assert tls_error(outer) == "certificate is not yet valid"
    handshake = httpx.ConnectError("x")
    handshake.__cause__ = ssl.SSLError(1, "handshake")
    assert tls_error(handshake)
    assert tls_error(httpx.ConnectError("[Errno -2] Name or service not known")) is None
    assert tls_error(httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] nope"))


def test_precheck_name_bounds_dead_dns(monkeypatch):
    import socket as socket_mod

    calls = []

    def slow_fail(name, *a, **k):
        calls.append(name)
        raise socket_mod.gaierror(-3, "Temporary failure in name resolution")

    monkeypatch.setattr(socket_mod, "getaddrinfo", slow_fail)
    for var in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "no_proxy",
        "NO_PROXY",
    ):
        monkeypatch.delenv(var, raising=False)
    g = Guard(load_endpoints())
    with pytest.raises(httpx.ConnectError, match="name lookup failed"):
        netguard.precheck_name(g, "https://www.wikipedia.org/", 1.0)
    with pytest.raises(httpx.ConnectError):  # remembered: no second wait
        netguard.precheck_name(g, "https://www.wikipedia.org/", 1.0)
    assert calls == ["www.wikipedia.org"]
    netguard.precheck_name(g, "http://1.1.1.1/", 1.0)  # IP literals need no lookup
    monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.9:3128")
    assert netguard.proxy_for("https://example.com/") == "http://10.0.0.9:3128"
    netguard.precheck_name(g, "https://example.com/", 1.0)  # the proxy resolves, so no local lookup
    assert calls == ["www.wikipedia.org"]
    monkeypatch.setenv("NO_PROXY", ".example.com")
    assert netguard.proxy_for("https://example.com/") is None
    assert netguard.proxy_for("https://www.example.com/") is None
    assert netguard.proxy_for("https://notexample.com/") == "http://10.0.0.9:3128"


def test_resolve_system_timeout(monkeypatch):
    import socket as socket_mod
    import time as time_mod

    monkeypatch.setattr(socket_mod, "getaddrinfo", lambda *a, **k: time_mod.sleep(2))
    with pytest.raises(TimeoutError):
        netguard.resolve_system(Guard(load_endpoints()), "example.com", 0.2)

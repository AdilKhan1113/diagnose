"""The desktop app: its private server, the native window (faked here) and the browser fallback."""

from __future__ import annotations

import json
import sys
import types
import urllib.request
from pathlib import Path

import pytest

from diagnose import desktop
from diagnose.api import create_app
from tests.test_session import _Stub


def _get(url: str) -> bytes:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=5) as r:
        return r.read()


def test_local_server_is_private_and_stops():
    with desktop.LocalServer() as server:
        assert server.url.startswith("http://127.0.0.1:")
        assert json.loads(_get(f"{server.url}/api/health"))["status"] == "ok"
    with pytest.raises(OSError):
        _get(f"{server.url}/api/health")


class _FakeWindow:
    """Answers the self-test's questions about the page, the way the real UI does."""

    def __init__(self, url: str, verdict: str) -> None:
        self.url, self.verdict, self.destroyed = url, verdict, False

    def evaluate_js(self, js: str):
        if "#verdict-title" in js:
            return self.verdict
        if "userAgent" in js:
            return "FakeWebView"
        return True

    def destroy(self) -> None:
        self.destroyed = True


def _fake_webview(monkeypatch, verdict="This network needs you to sign in.", fail=False) -> list[_FakeWindow]:
    windows: list[_FakeWindow] = []
    mod = types.ModuleType("webview")
    mod.settings = {}
    mod.errors = types.SimpleNamespace(WebViewException=type("WebViewException", (Exception,), {}))

    def create_window(title, url, **kwargs):
        windows.append(_FakeWindow(url, verdict))
        return windows[-1]

    def start(func=None, args=()):
        if fail:
            raise mod.errors.WebViewException("no display")
        if func:
            func(*args)

    mod.create_window, mod.start = create_window, start
    monkeypatch.setitem(sys.modules, "webview", mod)
    return windows


def test_app_opens_a_window_on_this_computer(monkeypatch):
    windows = _fake_webview(monkeypatch)
    monkeypatch.setattr(desktop.webbrowser, "open", lambda url: pytest.fail("should not need the browser"))
    assert desktop.main([]) == 0
    assert windows[0].url.endswith("/?mode=live")


@pytest.mark.parametrize("missing", [True, False], ids=["not installed", "no display"])
def test_app_falls_back_to_the_browser(monkeypatch, missing):
    if missing:
        monkeypatch.setitem(sys.modules, "webview", None)  # makes `import webview` raise ImportError
    else:
        _fake_webview(monkeypatch, fail=True)
    opened = []
    monkeypatch.setattr(desktop.webbrowser, "open", opened.append)

    class Interrupted:
        def wait(self) -> None:
            raise KeyboardInterrupt

    server = desktop.LocalServer  # keep the real server: only the final "wait forever" is cut short
    with server() as running:
        monkeypatch.setattr(desktop, "LocalServer", lambda: _Running(running.url))
        monkeypatch.setattr(desktop.threading, "Event", Interrupted)
        desktop.run_app()
    assert len(opened) == 1 and opened[0].endswith("/?mode=live")


class _Running:
    def __init__(self, url: str) -> None:
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None


def test_self_test_runs_a_demo_and_a_live_diagnosis(monkeypatch, tmp_path: Path, kb):
    real = desktop.LocalServer
    app = create_app(kb, live_prober=lambda: _Stub(outcome="inconclusive"))
    monkeypatch.setattr(desktop, "LocalServer", lambda: real(app))
    windows = _fake_webview(monkeypatch)
    out = tmp_path / "result.json"
    assert desktop.main(["--self-test", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["ok"] and "sign in" in report["demo_verdict"] and report["live"]
    assert windows[0].destroyed

    _fake_webview(monkeypatch, verdict="Something else")
    assert desktop.main(["--self-test", str(out)]) == 1
    _fake_webview(monkeypatch, fail=True)
    assert desktop.main(["--self-test", str(out)]) == 1
    assert "no native window" in json.loads(out.read_text(encoding="utf-8"))["error"]


def test_window_fits_small_screens():
    def on(width, height):
        return desktop.window_size(
            types.SimpleNamespace(screens=[types.SimpleNamespace(width=width, height=height)])
        )

    assert on(2560, 1440) == desktop.IDEAL_SIZE
    assert on(1366, 768) == (1040, 660)  # the most common small laptop screen
    assert on(1024, 768) == (942, 660)
    assert desktop.window_size(types.SimpleNamespace()) == desktop.IDEAL_SIZE  # size unknown

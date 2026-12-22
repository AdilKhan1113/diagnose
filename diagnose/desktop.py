"""The desktop app: the web UI in a native window, with its own private local server.

pywebview shows the page with the engine the system already has (Edge WebView2 on Windows, WebKit on macOS),
so nothing like a bundled browser is needed. The server listens on 127.0.0.1 on a free port and stops when the
window closes. If a native window can't be opened, the page opens in the default browser instead.

    diagnose app                      from an install that includes the "desktop" extra
    Diagnose.exe / Diagnose.app       the packaged apps (packaging/diagnose-app.spec)
    ... --self-test result.json       open the window, run a demo and a real diagnosis through it, and exit
"""

from __future__ import annotations

import argparse
import contextlib
import json
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any

import uvicorn

from diagnose import __version__
from diagnose.api import create_app

START_TIMEOUT_S = 15.0
IDEAL_SIZE = (1040, 860)


class LocalServer:
    """The web API on a free 127.0.0.1 port, in a background thread, for as long as the `with` block lasts."""

    def __init__(self, app: Any | None = None) -> None:
        # Bind here and hand the socket over: no gap in which another program could take the port.
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._sock.getsockname()[1]}"
        # log_config=None: a windowed app has no stdout or stderr for uvicorn's default log handlers.
        config = uvicorn.Config(
            app or create_app(), log_config=None, access_log=False, loop="asyncio", http="h11", lifespan="off"
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._sock]}, daemon=True, name="diagnose-server"
        )

    def __enter__(self) -> LocalServer:
        self._thread.start()
        deadline = time.monotonic() + START_TIMEOUT_S
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("the local Diagnose server did not start")
            time.sleep(0.02)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5)
        self._sock.close()


def window_size(webview: Any) -> tuple[int, int]:
    """The ideal size, or less on a small screen (many laptops are only 768 pixels high)."""
    try:
        screen = webview.screens[0]
        return min(IDEAL_SIZE[0], int(screen.width * 0.92)), min(IDEAL_SIZE[1], int(screen.height * 0.86))
    except Exception:  # the screen size is a nicety: never let it stop the app from opening
        return IDEAL_SIZE


def open_window(url: str, on_start: Callable[[Any], None] | None = None) -> bool:
    """Show `url` in a native window until it is closed. False if this machine can't open one."""
    try:
        import webview
    except ImportError:
        return False
    webview.settings["ALLOW_DOWNLOADS"] = True  # "Download HTML report"
    width, height = window_size(webview)
    try:
        window = webview.create_window(
            f"Diagnose {__version__}", url, width=width, height=height, min_size=(480, 480), text_select=True
        )
        if on_start:
            webview.start(on_start, (window,))
        else:
            webview.start()
    except webview.errors.WebViewException:
        return False
    return True


def run_app() -> None:
    with LocalServer() as server:
        url = f"{server.url}/?mode=live"
        if open_window(url):
            return
        webbrowser.open(url)
        if sys.stdout is not None:
            print(f"Diagnose is open in your browser: {url}\nPress Ctrl+C here to stop it.")
        with contextlib.suppress(KeyboardInterrupt):
            threading.Event().wait()


# ---- self-test (CI runs the packaged apps with it) --------------------------------------------------------
def _wait_js(window: Any, expression: str, timeout: float) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = window.evaluate_js(expression)
        if value:
            return value
        time.sleep(0.3)
    raise TimeoutError(f"the page never satisfied: {expression}")


def _live_run(base_url: str) -> dict[str, dict[str, Any]]:
    """A real, read-only diagnosis through the app's own API. Returns {test: outcome, error}."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(  # noqa: S310 - always our own http://127.0.0.1 server
        f"{base_url}/api/sessions",
        json.dumps({"mode": "live"}).encode(),
        {"Content-Type": "application/json"},
    )
    with opener.open(request, timeout=30) as response:
        run_id = json.load(response)["id"]
    with opener.open(f"{base_url}/api/sessions/{run_id}/events", timeout=180) as stream:
        events = [json.loads(line[6:]) for line in stream if line.startswith(b"data: ")]
    if events[-1]["type"] != "finished":
        raise RuntimeError(f"the live diagnosis ended with {events[-1]}")
    steps = events[-1]["result"]["steps"]
    return {s["test_id"]: {"outcome": s["outcome"], "error": s["error"]} for s in steps}


def self_test(out: Path) -> bool:
    """Drive the real window: run the Hotel Wi-Fi demo by clicking, then a real diagnosis. Writes a report."""
    report: dict[str, Any] = {"ok": False, "version": __version__}

    def drive(window: Any, base_url: str) -> None:
        try:
            _wait_js(window, "document.querySelectorAll('input[name=mode]').length === 2", 60)
            report["user_agent"] = window.evaluate_js("navigator.userAgent")
            report["opens_on_live"] = window.evaluate_js(
                "document.querySelectorAll('input[name=mode]')[1].checked"
            )
            window.evaluate_js("document.querySelectorAll('input[name=mode]')[0].click()")
            _wait_js(window, "!!document.querySelector('input[name=scenario][value=hotel_wifi]')", 20)
            window.evaluate_js("document.querySelector('input[name=scenario][value=hotel_wifi]').click()")
            window.evaluate_js("document.querySelector('button.start').click()")
            report["demo_verdict"] = _wait_js(
                window, "(document.querySelector('#verdict-title') || {}).textContent || ''", 60
            )
            report["live"] = _live_run(base_url)
            report["ok"] = (
                report["opens_on_live"] is True
                and "sign in" in report["demo_verdict"]
                and not any(s["error"] for s in report["live"].values())
            )
        except Exception as exc:  # recorded in the report: a windowed app has nowhere to print
            report["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            window.destroy()

    with LocalServer() as server:
        if not open_window(f"{server.url}/?mode=live", lambda window: drive(window, server.url)):
            report["error"] = "no native window could be opened"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return bool(report["ok"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="Diagnose")
    parser.add_argument("--self-test", type=Path, metavar="RESULT.json")
    args, _ = parser.parse_known_args(argv)  # macOS may add its own arguments to a double-clicked app
    if args.self_test:
        return 0 if self_test(args.self_test) else 1
    run_app()
    return 0

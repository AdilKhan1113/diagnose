"""Fault Lab web servers: the connectivity-check host, an HTTPS site, the 'shop' a user might name, and a
captive portal. Standard library only, so it runs on the system Python inside a network namespace.

    --bind IP:PORT:ROLE[:tls]   roles: check, secure, shop, portal
"""

from __future__ import annotations

import argparse
import socketserver
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTAL_LOGIN = "http://portal.lab.test/login"


class Handler(BaseHTTPRequestHandler):
    server_version = "LabNet/1.0"
    protocol_version = "HTTP/1.1"

    def _send(
        self, status: int, body: bytes = b"", ctype: str = "text/plain", headers: dict | None = None
    ) -> None:
        self.send_response(status)  # adds Date and Server headers
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if status != 204:
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and status != 204:
            self.wfile.write(body)

    def do_GET(self) -> None:  # the name is fixed by http.server
        role = self.server.role  # type: ignore[attr-defined]
        path = self.path.split("?")[0]
        if role == "check":
            if path == "/generate_204":
                return self._send(204)
            if path == "/connecttest.txt":
                return self._send(200, b"Microsoft Connect Test")
            return self._send(404, b"not found")
        if role in ("secure", "shop"):
            return self._send(200, f"<html><body>{role} ok</body></html>".encode(), "text/html")
        if role == "portal":
            host = (self.headers.get("Host") or "").split(":")[0]
            if host == "portal.lab.test" and path.startswith("/login"):
                page = b"<html><body><h1>Welcome to Lab Hotel Wi-Fi</h1><form>Room number <input></form></body></html>"
                return self._send(200, page, "text/html")
            return self._send(302, b"", headers={"Location": PORTAL_LOGIN, "Cache-Control": "no-store"})
        return self._send(500, b"unknown role")

    def log_message(self, fmt: str, *args: object) -> None:
        pass


class LabServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        # HTTPServer.server_bind does a reverse-DNS lookup of its own address before listening. Inside the
        # lab namespaces that lookup goes to an unreachable nameserver and stalls for seconds: skip it.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "lab", self.server_address[1]


def serve(ip: str, port: int, role: str, tls: ssl.SSLContext | None) -> ThreadingHTTPServer:
    httpd = LabServer((ip, port), Handler)
    httpd.role = role  # type: ignore[attr-defined]
    if tls is not None:
        httpd.socket = tls.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", action="append", required=True)
    ap.add_argument("--cert")
    ap.add_argument("--key")
    args = ap.parse_args()
    tls = None
    if args.cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(args.cert, args.key)
    for spec in args.bind:
        parts = spec.split(":")
        ip, port, role = parts[0], int(parts[1]), parts[2]
        serve(ip, port, role, tls if len(parts) > 3 and parts[3] == "tls" else None)
    threading.Event().wait()


if __name__ == "__main__":
    main()

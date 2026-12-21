"""Local web API: demo sessions over server-sent events, reports, and the localhost-only guards."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from diagnose.api import create_app
from tests.test_session import _Stub


@pytest.fixture(scope="module")
def client(kb):
    return TestClient(create_app(kb, live_prober=lambda: _Stub(outcome="inconclusive")))


def _events(client, run_id: str) -> list[dict]:
    out = []
    with client.stream("GET", f"/api/sessions/{run_id}/events") as r:
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
        for line in r.iter_lines():
            if line.startswith("data: "):
                out.append(json.loads(line[6:]))
    return out


def test_health_and_meta(client):
    assert client.get("/api/health").json()["status"] == "ok"
    meta = client.get("/api/meta").json()
    assert len(meta["hypotheses"]) == 15 and len(meta["tests"]) == 15
    assert any(s["id"] == "hotel_wifi" for s in meta["scenarios"])


def test_demo_session_streams_to_verdict_and_report(client):
    r = client.post("/api/sessions", json={"mode": "demo", "scenario": "hotel_wifi", "pace": 0})
    assert r.status_code == 201
    run_id = r.json()["id"]
    events = _events(client, run_id)
    types = [e["type"] for e in events]
    assert types[0] == "started" and types[-1] == "finished"
    assert "chose" in types and "observed" in types
    assert events[-1]["result"]["verdict"]["hypothesis"] == "captive_portal"
    md = client.get(f"/api/sessions/{run_id}/report").text
    assert md.startswith("# Network diagnosis report")
    html = client.get(f"/api/sessions/{run_id}/report", params={"format": "html", "redact": True})
    assert html.headers["content-type"].startswith("text/html") and "LAPTOP-7Q2M" not in html.text
    js = client.get(f"/api/sessions/{run_id}/report", params={"format": "json"}).json()
    assert js["result"]["verdict"]["confident"] is True


def test_resume_with_last_event_id(client):
    run_id = client.post(
        "/api/sessions", json={"mode": "demo", "scenario": "router_frozen", "pace": 0}
    ).json()["id"]
    full = _events(client, run_id)
    with client.stream("GET", f"/api/sessions/{run_id}/events", headers={"Last-Event-ID": "1"}) as r:
        rest = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]
    assert rest == full[2:]


def test_live_session_uses_the_live_prober(client):
    run_id = client.post("/api/sessions", json={"mode": "live"}).json()["id"]
    events = _events(client, run_id)
    assert events[-1]["result"]["platform"]["backend"] == "stub"


def test_errors(client):
    assert client.post("/api/sessions", json={"mode": "demo"}).status_code == 422
    assert client.post("/api/sessions", json={"mode": "demo", "scenario": "nope"}).status_code == 404
    bad_target = client.post(
        "/api/sessions", json={"mode": "demo", "scenario": "hotel_wifi", "target": "ftp://x"}
    )
    assert bad_target.status_code == 422
    assert client.get("/api/sessions/unknown/events").status_code == 404
    assert client.get("/api/sessions/unknown/report").json() == {"error": "unknown session"}


def test_report_before_finish_is_409(kb):
    class Slow(_Stub):
        def run(self, test_id, ctx):
            time.sleep(0.2)
            return super().run(test_id, ctx)

    c = TestClient(create_app(kb, live_prober=Slow))
    run_id = c.post("/api/sessions", json={"mode": "live"}).json()["id"]
    assert c.get(f"/api/sessions/{run_id}/report").status_code == 409


def test_dns_rebinding_and_csrf_guards(client):
    assert client.get("/api/health", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/api/health", headers={"Host": "127.0.0.1:8765"}).status_code == 200
    assert client.get("/api/health", headers={"Host": "[::1]:8765"}).status_code == 200
    cross = client.post(
        "/api/sessions",
        json={"mode": "demo", "scenario": "hotel_wifi"},
        headers={"Origin": "https://evil.example"},
    )
    assert cross.status_code == 403
    form = client.post(
        "/api/sessions", content="mode=live", headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    assert form.status_code == 415
    same = client.post(
        "/api/sessions",
        json={"mode": "demo", "scenario": "hotel_wifi", "pace": 0},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert same.status_code == 201
    assert client.get("/api/health").headers["x-content-type-options"] == "nosniff"
    assert "access-control-allow-origin" not in client.get("/api/health").headers


def test_ui_fallback_when_not_built(client):
    from diagnose import api

    r = client.get("/")
    assert r.status_code == 200
    assert ("isn't built" in r.text) or api.WEB_DIST.is_dir()


def test_session_store_is_bounded(kb):
    c = TestClient(create_app(kb))
    ids = [
        c.post("/api/sessions", json={"mode": "demo", "scenario": "hotel_wifi", "pace": 0}).json()["id"]
        for _ in range(22)
    ]
    assert c.get(f"/api/sessions/{ids[0]}/events").status_code == 404
    assert c.get(f"/api/sessions/{ids[-1]}/events").status_code == 200

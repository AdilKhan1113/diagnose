"""Ticket reports and redaction."""

from __future__ import annotations

import json
import re

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diagnose.engine.session import Session
from diagnose.probes.fake import FakeProber, load_scenario
from diagnose.report import build, redact_doc, render
from diagnose.report.redact import Redactor, collect_secrets


@pytest.fixture(scope="module")
def hotel(kb):
    # threshold 1.0 and min_ig 0 make the session run every test, so every raw value appears in the report.
    from diagnose.engine.policy import PolicyConfig

    cfg = PolicyConfig(threshold=1.0, min_ig=0.0)
    return Session(kb, FakeProber(load_scenario("hotel_wifi"), kb), config=cfg).run()


def test_markdown_report_has_every_section(hotel):
    md = render(build(hotel), "md")
    for heading in ("# Network diagnosis report", "## Verdict", "## What to do", "## Evidence", "## Tests run",
                    "## All causes considered", "## System details"):  # fmt: skip
        assert heading in md
    assert "Network needs a sign-in page" in md
    assert "Captive portal check" in md and "| redirected |" in md
    assert len(hotel.steps) == 13
    assert "Nothing was uploaded" in md
    assert "LAPTOP-7Q2M" in md  # not redacted by default


def test_html_report_is_self_contained_and_escaped(kb):
    scenario = load_scenario("hotel_wifi")
    scenario = scenario.model_copy(
        update={"platform": {**scenario.platform, "hostname": "<script>alert(1)</script>"}}
    )
    result = Session(kb, FakeProber(scenario, kb)).run()
    html = render(build(result), "html")
    assert html.startswith("<!DOCTYPE html>")
    assert "<script>alert(1)" not in html and "&lt;script&gt;" in html
    assert "http://" not in re.sub(r"http://(login\.grandhotel|neverssl|www\.msftconnecttest|captive\.apple|"
                                   r"connectivitycheck)[^\s<\"]*", "", html)  # no external resources  # fmt: skip
    assert 'lang="en"' in html and "prefers-color-scheme" in html


def test_json_report_round_trips(hotel):
    from diagnose.report import ReportDoc

    doc = build(hotel)
    data = json.loads(render(doc, "json"))
    assert data["result"]["verdict"]["hypothesis"] == "captive_portal"
    again = ReportDoc.model_validate(data)
    assert again.result.verdict == doc.result.verdict


def test_redaction_removes_identifiers_but_keeps_meaning(hotel):
    doc = build(hotel, redact=True)
    text = render(doc, "json") + render(doc, "md") + render(doc, "html")
    for secret in ("10.24.81.137", "10.24.80.1", "a4:2b:8c:11:3e:90", "GrandHotel-Guest", "LAPTOP-7Q2M"):
        assert secret.lower() not in text.lower()
    assert "[private-IP-1]" in text and "[MAC-1]" in text and "[SSID]" in text and "[HOST]" in text
    assert "1.1.1.1" in text and "8.8.8.8" in text  # well-known endpoints stay readable
    assert doc.redacted and "Redacted:** yes" in render(doc, "md")
    # Re-redacting is harmless.
    assert redact_doc(doc).result.verdict.hypothesis == "captive_portal"


def test_redactor_details():
    r = Redactor(keep_ips={"1.1.1.1"}, secrets=[("PC", "[HOST]"), ("Home", "[SSID]"), ("Home-5G", "[SSID]")])
    out = r.text("PC at 192.168.1.5/24 via 192.168.1.1, APIPA 169.254.3.3, public 81.2.69.160, dns 1.1.1.1")
    assert out == (
        "[HOST] at [private-IP-1]/24 via [private-IP-2], APIPA [APIPA-IP-1], public [public-IP-1], dns 1.1.1.1"
    )
    assert r.text("192.168.1.5 again") == "[private-IP-1] again"  # stable tokens
    assert r.text("PCIe adapter on Home-5G") == "PCIe adapter on [SSID]"  # whole words, longest first
    assert r.text("mac 3C-9C-0F-11-22-33 and 3c:9c:0f:11:22:33") == "mac [MAC-1] and [MAC-1]"
    assert r.text("fe80::1c2b:3d4e:5f60:7182%12 and ::1") == "[IPv6-1] and ::1"
    assert r.text("Windows 10.0.19045.3803 at 12:30:45, mask 255.255.255.0, 127.0.0.1") == (
        "Windows 10.0.19045.3803 at 12:30:45, mask 255.255.255.0, 127.0.0.1"
    )
    assert r.value({"10.0.0.1": [1, "10.0.0.2"], "n": 3}) == {"[private-IP-3]": [1, "[private-IP-4]"], "n": 3}


def test_collect_secrets():
    found = collect_secrets({"platform": {"hostname": "box"}, "steps": [{"raw": {"ssid": "Net"}}], "x": [1]})
    assert ("box", "[HOST]") in found and ("Net", "[SSID]") in found


@given(st.ip_addresses(v=4))
def test_any_private_or_public_ipv4_is_redacted(ip):
    r = Redactor(keep_ips=set())
    text = f"address {ip} here"
    out = r.text(text)
    if ip.is_loopback or ip.is_unspecified or str(ip).startswith("255."):
        assert out == text
    else:
        assert str(ip) not in out

"""The command-line interface (demo backend, so no network is touched)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from diagnose.cli import app

runner = CliRunner()


def test_run_demo_json():
    res = runner.invoke(app, ["run", "--demo", "hotel_wifi", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)
    assert data["result"]["verdict"]["hypothesis"] == "captive_portal"
    assert data["result"]["platform"]["backend"] == "demo"


def test_run_demo_plain_output_and_reports(tmp_path: Path):
    md, html, js = tmp_path / "r.md", tmp_path / "r.html", tmp_path / "r.json"
    res = runner.invoke(app, ["run", "--demo", "router_frozen", "--pace", "0", "--report", str(md)])
    assert res.exit_code == 0, res.output
    assert "Checking " in res.output and "Verdict" in res.output
    assert md.read_text(encoding="utf-8").startswith("# Network diagnosis report")
    assert (
        runner.invoke(app, ["run", "--demo", "router_frozen", "--pace", "0", "--report", str(html)]).exit_code
        == 0
    )
    assert html.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    res = runner.invoke(app, ["run", "--demo", "router_frozen", "--json", "--redact", "--report", str(js)])
    assert res.exit_code == 0
    assert json.loads(js.read_text(encoding="utf-8"))["redacted"] is True


def test_report_command_rerenders_and_redacts(tmp_path: Path):
    js = tmp_path / "r.json"
    runner.invoke(app, ["run", "--demo", "hotel_wifi", "--json", "--report", str(js)])
    out = tmp_path / "out.html"
    res = runner.invoke(app, ["report", str(js), "--out", str(out), "--redact"])
    assert res.exit_code == 0, res.output
    text = out.read_text(encoding="utf-8")
    assert "LAPTOP-7Q2M" not in text and "[HOST]" in text
    res = runner.invoke(app, ["report", str(js)])
    assert res.exit_code == 0 and "# Network diagnosis report" in res.stdout
    bad = runner.invoke(app, ["report", str(js), "--format", "pdf"])
    assert bad.exit_code != 0


def test_scenarios_and_bad_demo():
    res = runner.invoke(app, ["scenarios"])
    assert res.exit_code == 0 and "hotel_wifi" in res.output
    res = runner.invoke(app, ["run", "--demo", "nope", "--json"])
    assert res.exit_code == 2


def test_run_with_target_and_options():
    res = runner.invoke(
        app,
        ["run", "--demo", "isp_outage", "--json", "--target", "shop.example", "--lambda", "0", "--threshold", "0.95",
         "--budget", "30", "--allow-slow"],
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    data = json.loads(res.stdout)["result"]
    assert data["target"] == "shop.example" and data["config"]["lambda"] == 0.0 and data["allow_slow"]
    bad = runner.invoke(app, ["run", "--demo", "isp_outage", "--json", "--target", "ftp://x"])
    assert bad.exit_code == 2


def test_capture_fixtures(tmp_path: Path, monkeypatch):
    from diagnose.probes import capture
    from diagnose.probes.netguard import CommandResult

    def fake(argv, timeout=10.0):
        if argv[0] == "nmcli":
            return CommandResult(tuple(argv), None, "", "", missing=True)
        return CommandResult(tuple(argv), 0, "inet 192.168.1.9 SSID: Secret-Net\n", "")

    monkeypatch.setattr(capture, "run_command", fake)
    res = runner.invoke(app, ["capture-fixtures", "--out", str(tmp_path)])
    assert res.exit_code == 0, res.output
    files = sorted(tmp_path.iterdir())
    assert files and all(
        "192.168.1.9" not in f.read_text(encoding="utf-8")
        and "Secret-Net" not in f.read_text(encoding="utf-8")
        for f in files
    )


def test_version():
    assert runner.invoke(app, ["version"]).output.startswith("diagnose ")


def test_live_view_and_verdict_render(kb):
    from rich.console import Console

    from diagnose.cli_view import LiveView, bar, verdict_panel
    from diagnose.engine.session import Session
    from diagnose.probes.fake import FakeProber, load_scenario
    from tests.test_session import _Stub

    view = LiveView()
    console = Console(record=True, width=120)
    for ev in Session(kb, FakeProber(load_scenario("isp_outage"), kb)).events():
        view.feed(ev)
        console.print(view.render())
        if ev.type == "finished":
            console.print(verdict_panel(ev.result))
    text = console.export_text()
    assert "Most likely causes" in text and "running" in text and "Verdict" in text
    assert "%" in text  # bars always carry their number
    unsure = Session(kb, _Stub()).run()
    console = Console(record=True, width=120)
    console.print(verdict_panel(unsure))
    out = console.export_text()
    assert "not sure" in out and "Check by hand" in out
    assert len(bar(0.5, 10).plain) == 10 and len(bar(1.0, 10).plain) == 10 and len(bar(0.0, 10).plain) == 10


def test_learn_command_and_learned_priors_in_run(tmp_path: Path, monkeypatch):
    from diagnose import priors_store

    monkeypatch.setattr(priors_store, "default_path", lambda: tmp_path / "learned.json")
    res = runner.invoke(app, ["learn", "--confirm", "gateway_down"])
    assert res.exit_code == 0, res.output
    assert "1 confirmed diagnoses" in res.output
    assert runner.invoke(app, ["learn", "--confirm", "nope"]).exit_code == 2
    assert runner.invoke(app, ["learn"]).exit_code == 0
    # Live runs start from the learned priors (here with a stub prober, so no network is touched).
    from diagnose import probes
    from tests.test_session import _Stub

    monkeypatch.setattr(probes, "get_prober", lambda: _Stub())
    res = runner.invoke(app, ["run", "--no-input", "--budget", "5"])
    assert res.exit_code == 0, res.output
    assert "priors learned from 1 confirmed" in res.output
    res = runner.invoke(app, ["learn", "--reset"])
    assert res.exit_code == 0 and not (tmp_path / "learned.json").exists()


@pytest.mark.parametrize("extra", [["--json"], ["--pace", "0"]], ids=["json", "plain"])
def test_redirected_output_is_utf8_even_with_a_legacy_code_page(extra):
    """Windows gives pipes cp1252, which can't encode the arrows in the output. Forced here on every OS."""
    proc = subprocess.run(
        [sys.executable, "-m", "diagnose", "run", "--demo", "hotel_wifi", *extra],
        capture_output=True,
        env={**os.environ, "PYTHONIOENCODING": "cp1252"},
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    text = proc.stdout.decode("utf-8")  # raises if the output isn't UTF-8
    if "--json" in extra:
        assert json.loads(text)["result"]["verdict"]["hypothesis"] == "captive_portal"
    else:
        assert "→" in text

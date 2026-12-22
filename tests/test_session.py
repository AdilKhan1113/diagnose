"""Whole diagnosis runs on the fake backend."""

from __future__ import annotations

from typing import Any

import pytest

from diagnose.engine.policy import PolicyConfig, StopReason
from diagnose.engine.session import Session
from diagnose.probes.base import ProbeContext, ProbeResult
from diagnose.probes.fake import FakeProber, Scenario, list_scenarios, load_scenario


@pytest.mark.parametrize("scenario", list_scenarios(), ids=lambda s: s.id)
def test_every_demo_scenario_reaches_its_true_cause(kb, scenario):
    session = Session(kb, FakeProber(scenario, kb), target=scenario.target)
    result = session.run()
    assert result.verdict.hypothesis == scenario.truth
    assert result.verdict.confident is scenario.expect_confident
    if scenario.expect_confident:
        assert result.verdict.stop_reason is StopReason.CONFIDENT
    else:
        assert result.verdict.human_checks  # an unsure verdict always says what to check by hand
    assert len(result.steps) <= 8
    assert result.verdict.fixes  # OS-specific fix steps present


def test_hotel_wifi_story(kb):
    result = Session(kb, FakeProber(load_scenario("hotel_wifi"), kb)).run()
    v = result.verdict
    assert v.hypothesis == "captive_portal"
    assert v.headline.startswith("This network needs you to sign in")
    assert 2 <= len(v.evidence) <= 4
    assert v.evidence[0].test_id == "captive_check" and v.evidence[0].supports
    assert result.platform["backend"] == "demo"
    assert result.elapsed_s == pytest.approx(sum(s.duration for s in result.steps))


def test_event_stream_shape(kb):
    events = list(Session(kb, FakeProber(load_scenario("hotel_wifi"), kb)).events())
    assert events[0].type == "started"
    assert events[-1].type == "finished"
    middle = [e.type for e in events[1:-1]]
    assert middle == ["chose", "observed"] * (len(middle) // 2)
    first_choice = events[1]
    assert first_choice.reason.startswith("Checking ")
    assert first_choice.ranking[0].test_id == first_choice.test_id


class _Stub:
    """A prober that returns a fixed outcome (or raises) for every test."""

    os_family = "linux"

    def __init__(self, outcome: str | None = "inconclusive", raise_for: set[str] | None = None):
        self.outcome = outcome
        self.raise_for = raise_for or set()
        self.calls: list[str] = []

    def run(self, test_id: str, ctx: ProbeContext) -> ProbeResult:
        self.calls.append(test_id)
        if test_id in self.raise_for:
            raise RuntimeError("tool exploded")
        return ProbeResult(test_id=test_id, outcome=self.outcome or "???", duration=0.5)

    def platform_info(self) -> dict[str, Any]:
        return {"os_family": "linux", "backend": "stub"}


def test_probe_exception_becomes_inconclusive(kb):
    stub = _Stub(outcome="inconclusive", raise_for={"link_status", "ip_config"})
    result = Session(kb, stub).run()
    errored = [s for s in result.steps if s.error]
    assert errored and all(s.outcome == "inconclusive" for s in errored)
    assert "tool exploded" in errored[0].error


def test_unknown_outcome_becomes_inconclusive(kb):
    result = Session(kb, _Stub(outcome="purple")).run()
    assert all(s.outcome == "inconclusive" for s in result.steps)
    assert all("unknown outcome" in (s.error or "") for s in result.steps)


def test_honest_result_when_not_confident(kb):
    # Every test inconclusive: nothing can be learned, so the verdict must say so.
    result = Session(kb, _Stub()).run()
    v = result.verdict
    assert not v.confident
    assert v.stop_reason in (StopReason.NO_INFORMATIVE_TEST, StopReason.BUDGET)
    assert "couldn't be sure" in v.message
    assert len(v.top) == 3
    assert len(v.human_checks) >= 3
    assert any("--allow-slow" in c for c in v.human_checks)


def test_time_budget_stops_the_run(kb):
    result = Session(kb, _Stub(), config=PolicyConfig(budget_s=1.2)).run()
    assert result.verdict.stop_reason is StopReason.BUDGET
    assert result.elapsed_s <= 1.2 + 0.5


def test_target_enables_site_down_and_target_test(kb):
    scenario = Scenario(
        id="t",
        title="t",
        truth="site_down",
        os="linux",
        target="shop.example",
        results={},
    )
    result = Session(kb, FakeProber(scenario, kb), target="shop.example").run()
    assert result.verdict.hypothesis == "site_down"
    assert "target_site" in [s.test_id for s in result.steps]
    assert "site_down" in {b.id for b in result.belief}
    # Without a target the hypothesis doesn't exist at all.
    no_target = Session(kb, _Stub())
    assert "site_down" not in no_target.model.hypotheses


def test_blank_target_means_no_target(kb):
    assert Session(kb, _Stub(), target="   ").target is None


def test_fake_prober_validates_scenarios(kb):
    with pytest.raises(ValueError, match="truth"):
        FakeProber(Scenario(id="x", title="x", truth="nope"), kb)
    bad = Scenario(id="x", title="x", truth="no_fault", results={"link_status": {"outcome": "x"}})
    with pytest.raises(ValueError, match="outcome"):
        FakeProber(bad, kb)


def test_fake_prober_seeded_sampling_is_reproducible(kb):
    sc = Scenario(id="x", title="x", truth="wifi_weak")
    ctx_session = Session(kb, FakeProber(sc, kb))
    a = [FakeProber(sc, kb, seed=7).run(t, ctx_session.ctx).outcome for t in kb.test_ids]
    b = [FakeProber(sc, kb, seed=7).run(t, ctx_session.ctx).outcome for t in kb.test_ids]
    assert a == b


def test_healthy_connection_with_a_marginal_wifi_signal(kb):
    """A real run on a laptop at -70 dBm: everything works, but the weak reading keeps it under 90%."""
    scenario = Scenario(
        id="t", title="t", truth="no_fault", os="linux", results={"wifi_signal": {"outcome": "weak"}}
    )
    v = Session(kb, FakeProber(scenario, kb)).run().verdict
    assert v.hypothesis == "no_fault" and not v.confident and v.confidence > 0.8
    assert v.message.startswith("Your connection looks healthy right now")
    assert "cause is" not in v.message  # "the most likely cause is No network fault found" helps nobody
    assert v.evidence[-1].test_id == "wifi_signal" and not v.evidence[-1].supports  # why it isn't sure
    assert len(v.evidence) <= 4


def test_a_mac_skips_the_slow_wifi_reading_when_faster_tests_settle_it(kb):
    """From a real MacBook: reading the Wi-Fi signal took 4.7 s, more than half of a healthy 8.7 s run."""
    measured = {
        "ip_config": ("dhcp_ok", 0.03),
        "clock_check": ("ok", 0.04),
        "captive_check": ("clean", 0.04),
        "wifi_signal": ("strong", 4.7),
        "dns_system": ("ok", 0.02),
        "loss_latency": ("good", 3.9),
    }
    results = {t: {"outcome": o, "duration": d} for t, (o, d) in measured.items()}

    def run(os_family):
        scenario = Scenario(id="t", title="t", truth="no_fault", os=os_family, results=results)
        return Session(kb, FakeProber(scenario, kb)).run()

    mac = run("macos")
    assert mac.verdict.confident and mac.verdict.hypothesis == "no_fault"
    assert "wifi_signal" not in [s.test_id for s in mac.steps]
    assert mac.elapsed_s < 5
    assert "wifi_signal" in [s.test_id for s in run("linux").steps]  # quick there, so still worth it

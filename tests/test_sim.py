"""Simulator: case generation, strategies, metrics, reproducibility and the noise-free recovery property."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from diagnose.engine.policy import PolicyConfig
from diagnose.knowledge.loader import build_knowledge
from diagnose.knowledge.models import HypothesesFile, PriorsFile, TestsFile
from diagnose.resultsdoc import read_section, replace_section
from diagnose.sim.cases import generate_cases
from diagnose.sim.evaluate import evaluate
from diagnose.sim.report import md_table, svg_chart
from diagnose.sim.run import DIAGNOSE, simulate, write_results
from diagnose.sim.strategies import CHECKLIST_ORDER, decision_tree, make_checklist, make_diagnose


def test_cases_are_reproducible_and_complete(kb):
    a = generate_cases(kb, 50, seed=1)
    b = generate_cases(kb, 50, seed=1)
    c = generate_cases(kb, 50, seed=2)
    assert a == b and a != c
    for case in a:
        assert case.truth in kb.applicable_hypotheses(case.facts)
        for tid in kb.test_ids:
            test = kb.test(tid)
            if set(test.requires).issubset(case.facts):
                assert case.outcomes[tid] in test.outcomes
            else:
                assert tid not in case.outcomes


def test_site_down_only_with_target(kb):
    for case in generate_cases(kb, 400, seed=3, p_target=0.5):
        if case.truth == "site_down":
            assert case.target is not None


def test_invalid_generation_parameters(kb):
    with pytest.raises(ValueError):
        generate_cases(kb, 1, seed=0, p_target=1.5)
    with pytest.raises(ValueError):
        generate_cases(kb, 1, seed=0, noise=-0.1)


def test_noise_changes_outcomes(kb):
    clean = generate_cases(kb, 200, seed=5, noise=0.0)
    noisy = generate_cases(kb, 200, seed=5, noise=1.0)
    assert sum(a.outcomes != b.outcomes for a, b in zip(clean, noisy, strict=True)) > 150


def test_checklist_order_covers_every_test(kb):
    assert set(CHECKLIST_ORDER) == set(kb.test_ids)


def test_strategies_and_metrics(kb):
    cases = generate_cases(kb, 120, seed=7)
    metrics = evaluate(
        kb,
        cases,
        {"d": make_diagnose(), "c": make_checklist(), "c_slow": make_checklist(True), "t": decision_tree},
    )
    for m in metrics.values():
        assert m.n == 120
        assert 0 <= m.top1 <= m.top3 <= m.n
        assert m.mean_tests > 0 and m.mean_seconds > 0
        assert sum(m.confusion.values()) == 120
        assert sum(m.per_truth.values()) == 120
    assert metrics["d"].confident_share is not None
    assert metrics["c"].confident_share is None
    # The checklist runs every applicable non-opt-in test; Diagnose runs fewer.
    assert metrics["c"].mean_tests > metrics["d"].mean_tests
    assert metrics["c_slow"].mean_tests == pytest.approx(metrics["c"].mean_tests + 1)
    assert metrics["t"].accuracy_for("nonexistent") is None


def test_decision_tree_follows_its_flowchart(kb):
    from diagnose.sim.cases import Case

    def run(outcomes, target=None):
        return decision_tree(kb, Case(0, "no_fault", target, outcomes)).ranked

    assert run({"link_status": "down", "wifi_signal": "disconnected"})[0] == "wifi_disconnected"
    assert run({"link_status": "up", "ip_config": "apipa"})[0] == "dhcp_failure"
    assert run({"ip_config": "dhcp_ok", "ping_gateway": "fail", "subnet_sanity": "mismatch"})[0] == (
        "bad_static_config"
    )
    assert run({"ping_public_ip": "fail", "captive_check": "redirected"})[0] == "captive_portal"
    assert run({"dns_system": "fail", "dns_direct": "ok"})[0] == "dns_misconfigured"
    assert run({"https_check": "tls_error", "clock_check": "skewed"})[0] == "clock_skew"
    assert run({"target_site": "fail"}, target="x.example")[0] == "site_down"
    # site_down is filtered out when there is no target.
    assert "site_down" not in run({"target_site": "fail"})
    assert run({})[0] == "no_fault"


def test_simulate_is_reproducible_and_writes_results(kb, tmp_path: Path):
    a = simulate(kb, 60, seed=11, sweep_cases=20)
    b = simulate(kb, 60, seed=11, sweep_cases=20)
    for name in a.metrics:
        assert a.metrics[name].top1 == b.metrics[name].top1
        assert a.metrics[name].tests == b.metrics[name].tests
    results = tmp_path / "RESULTS.md"
    replace_section(results, "lab", "lab numbers stay put")
    chart = write_results(kb, a, results)
    text = results.read_text(encoding="utf-8")
    assert chart.exists() and chart.read_text(encoding="utf-8").startswith("<svg")
    assert "<!-- BEGIN simulator -->" in text and "lab numbers stay put" in text
    assert text.index("BEGIN simulator") < text.index("BEGIN lab")  # fixed order
    assert "flatters" in text  # the honesty note is always present
    assert read_section(results, "lab") == "lab numbers stay put"
    # Regenerating replaces, not appends.
    write_results(kb, a, results)
    assert results.read_text(encoding="utf-8").count("<!-- BEGIN simulator -->") == 1


def test_results_doc_section_rules(tmp_path: Path):
    p = tmp_path / "R.md"
    assert read_section(p, "lab") is None
    replace_section(p, "simulator", "sim")
    replace_section(p, "lab", "lab")
    assert read_section(p, "simulator") == "sim"
    with pytest.raises(ValueError):
        replace_section(p, "other", "x")
    p2 = tmp_path / "R2.md"
    replace_section(p2, "lab", "lab")
    replace_section(p2, "simulator", "sim")
    assert p2.read_text(encoding="utf-8").index("BEGIN simulator") < p2.read_text(encoding="utf-8").index(
        "BEGIN lab"
    )


def test_md_table_and_chart(kb):
    assert md_table(["a", "b"], [["1", "2"]]).splitlines()[1] == "| :--- | ---: |"
    metrics = evaluate(kb, generate_cases(kb, 10, seed=1), {DIAGNOSE: make_diagnose(), "t": decision_tree})
    svg = svg_chart(metrics, DIAGNOSE, "t & <chart>")
    assert svg.count("<rect") > 4 and "&amp;" in svg and "<title>" in svg


# ---- property: noise-free tables + enough tests → the truth is always recovered -----------------------
def _coded_knowledge(n: int):
    """n hypotheses, ceil(log2 n) binary tests: test k reads bit k of the hypothesis index exactly."""
    bits = max(1, (n - 1).bit_length())
    fix = {"windows": ["x"], "macos": ["x"], "linux": ["x"]}
    hyps = [
        {"id": f"h{i}", "name": f"H{i}", "headline": "x", "explanation": "x", "confirm": "x", "fixes": fix}
        for i in range(n)
    ]
    tests = []
    for k in range(bits):
        lik = {}
        for i in range(n):
            bit = (i >> k) & 1
            lik[f"h{i}"] = {"zero": 1.0 - bit, "one": float(bit), "inconclusive": 0.0}
        tests.append(
            {
                "id": f"bit{k}",
                "name": f"bit {k}",
                "description": "x",
                "cost": 1.0,
                "outcomes": ["zero", "one", "inconclusive"],
                "likelihoods": lik,
            }
        )
    return build_knowledge(
        HypothesesFile.model_validate({"hypotheses": hyps}),
        TestsFile.model_validate({"tests": tests}),
        PriorsFile.model_validate({"priors": {f"h{i}": 1.0 for i in range(n)}}),
        floor=0.0,
    )


@settings(max_examples=25, deadline=None)
@given(st.integers(min_value=2, max_value=12), st.integers(min_value=0, max_value=10_000))
def test_noise_free_simulation_recovers_truth(n, seed):
    kb = _coded_knowledge(n)
    cases = generate_cases(kb, 30, seed=seed, p_target=0.0, noise=0.0)
    m = evaluate(kb, cases, {"d": make_diagnose(PolicyConfig(threshold=0.999, min_ig=1e-6))})["d"]
    assert m.top1 == m.n


def test_calibration_metrics(kb):
    m = evaluate(kb, generate_cases(kb, 150, seed=9), {"d": make_diagnose()})["d"]
    assert m.confident + (m.confident_known - m.confident) == 150
    assert m.confident_correct + m.unsure_correct == m.top1
    if m.confident:
        assert 0.0 <= (m.accuracy_when_confident or 0) <= 1.0


def test_cli_simulate(tmp_path: Path):
    from typer.testing import CliRunner

    from diagnose.cli import app

    out = tmp_path / "RESULTS.md"
    res = CliRunner().invoke(
        app, ["simulate", "--cases", "30", "--seed", "3", "--sweep", "0", "--out", str(out)]
    )
    assert res.exit_code == 0, res.output
    assert "Decision tree" in res.output
    assert out.exists() and (tmp_path / "img" / "simulator.svg").exists()
    res = CliRunner().invoke(app, ["simulate", "--cases", "5", "--no-write", "--sweep", "0"])
    assert res.exit_code == 0
    assert CliRunner().invoke(app, ["version"]).output.startswith("diagnose ")


def test_cases_sample_an_os_mix(kb):
    cases = generate_cases(kb, 600, seed=4)
    counts = {o: sum(c.os == o for c in cases) for o in ("windows", "macos", "linux")}
    assert counts["windows"] > counts["macos"] > counts["linux"] > 0
    only_linux = generate_cases(kb, 50, seed=4, os_mix={"linux": 1.0})
    assert {c.os for c in only_linux} == {"linux"}


def test_strategy_time_uses_the_cost_on_that_system(kb):
    cases = generate_cases(kb, 60, seed=3)
    mac, other = (next(c for c in cases if (c.os == "macos") is want) for want in (True, False))
    for case in (mac, other):
        r = make_checklist()(kb, case)
        assert r.seconds == pytest.approx(sum(kb.model_for(case.os).tests[t].cost for t in r.tests))
        extra = 3.5 if case.os == "macos" else 0.0
        assert r.seconds == pytest.approx(sum(kb.test(t).cost for t in r.tests) + extra)

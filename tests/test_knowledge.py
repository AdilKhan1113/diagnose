"""Knowledge-base validation, the probability floor, and the safety rules for fix text."""

from __future__ import annotations

import copy
import math
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from diagnose.knowledge import KnowledgeError, load_knowledge
from diagnose.knowledge.loader import apply_floor, build_knowledge
from diagnose.knowledge.models import HypothesesFile, PriorsFile, TestsFile
from diagnose.paths import knowledge_dir

KDIR = knowledge_dir()


def _raw() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    load = lambda n: yaml.safe_load((KDIR / n).read_text(encoding="utf-8"))  # noqa: E731
    return load("hypotheses.yaml"), load("tests.yaml"), load("priors.yaml")


def _build(h: dict[str, Any], t: dict[str, Any], p: dict[str, Any]):
    return build_knowledge(
        HypothesesFile.model_validate(h), TestsFile.model_validate(t), PriorsFile.model_validate(p)
    )


# ---- the shipped knowledge base -------------------------------------------------------------------------
def test_shipped_knowledge_base_is_valid(kb):
    assert len(kb.hypotheses) == 15
    assert len(kb.tests) == 15
    assert math.fsum(kb.priors.values()) == pytest.approx(1.0)
    for t in kb.model.tests.values():
        assert "inconclusive" in t.outcomes
        for row in t.likelihood:
            assert math.fsum(row) == pytest.approx(1.0, abs=1e-12)
            assert min(row) >= kb.floor - 1e-12


def test_every_hypothesis_has_content_for_every_os(kb):
    for h in kb.hypotheses:
        assert h.headline and h.explanation and h.confirm
        for os_family in ("windows", "macos", "linux"):
            assert h.fixes.for_os(os_family)


def test_lookup_helpers(kb):
    assert kb.hypothesis("dns_failure").name
    assert kb.test("ping_gateway").cost > 0
    with pytest.raises(KeyError):
        kb.hypothesis("nope")
    with pytest.raises(KeyError):
        kb.test("nope")


def test_site_down_requires_a_named_site(kb):
    assert "site_down" not in kb.applicable_hypotheses(set())
    assert "site_down" in kb.applicable_hypotheses({"target_site"})
    pri = kb.session_priors(set())
    assert "site_down" not in pri and math.fsum(pri.values()) == pytest.approx(1.0)
    assert len(kb.session_model(set()).hypotheses) == 14


FORBIDDEN = [
    r"\b(disable|turn off|switch off|uninstall)\b[^.]*"
    r"\b(firewall|antivirus|anti-virus|defender|security software)",
    r"\binstall\b(?![^.]*\b(windows update|official|maker's support)\b)",
    r"\bdownload\b",
]


def test_fix_text_never_suggests_unsafe_actions(kb):
    for h in kb.hypotheses:
        texts = [*h.fixes.windows, *h.fixes.macos, *h.fixes.linux, *h.next_steps]
        for tech in h.technical.values():
            texts += tech
        for text in texts:
            for pattern in FORBIDDEN:
                assert not re.search(pattern, text, re.IGNORECASE), f"{h.id}: {text!r}"


def test_loading_is_cached_and_custom_dir_works(tmp_path: Path):
    assert load_knowledge() is load_knowledge()
    for name in ("hypotheses.yaml", "tests.yaml", "priors.yaml"):
        (tmp_path / name).write_text((KDIR / name).read_text(encoding="utf-8"), encoding="utf-8")
    assert load_knowledge(tmp_path).hypothesis_ids == load_knowledge().hypothesis_ids


# ---- validation errors -------------------------------------------------------------------------------
def _mutate_row(t: dict[str, Any], test_id: str, hyp: str, row: dict[str, float]) -> None:
    for test in t["tests"]:
        if test["id"] == test_id:
            test["likelihoods"][hyp] = row


def test_row_must_sum_to_one():
    h, t, p = _raw()
    _mutate_row(t, "link_status", "no_fault", {"up": 0.9, "down": 0.2, "inconclusive": 0.1})
    with pytest.raises(KnowledgeError, match="sums to"):
        _build(h, t, p)


def test_row_must_name_exact_outcomes():
    h, t, p = _raw()
    _mutate_row(t, "link_status", "no_fault", {"up": 0.9, "sideways": 0.1})
    with pytest.raises(KnowledgeError, match="don't match"):
        _build(h, t, p)


def test_probabilities_in_range():
    h, t, p = _raw()
    _mutate_row(t, "link_status", "no_fault", {"up": 1.2, "down": -0.2, "inconclusive": 0.0})
    with pytest.raises(KnowledgeError, match=r"\[0, 1\]"):
        _build(h, t, p)


def test_missing_hypothesis_row():
    h, t, p = _raw()
    del t["tests"][0]["likelihoods"]["no_fault"]
    with pytest.raises(KnowledgeError, match="missing"):
        _build(h, t, p)


def test_priors_must_match_hypotheses():
    h, t, p = _raw()
    p2 = copy.deepcopy(p)
    del p2["priors"]["no_fault"]
    with pytest.raises(KnowledgeError, match=r"priors\.yaml"):
        _build(h, t, p2)
    p3 = copy.deepcopy(p)
    p3["priors"]["no_fault"] = 0
    with pytest.raises(KnowledgeError, match="positive"):
        _build(h, t, p3)


def test_every_test_needs_inconclusive():
    _h, t, _p = _raw()
    t["tests"][0]["outcomes"] = ["up", "down"]
    with pytest.raises(ValueError, match="inconclusive"):
        TestsFile.model_validate(t)


def test_unknown_fields_and_facts_rejected():
    h, t, p = _raw()
    h2 = copy.deepcopy(h)
    h2["hypotheses"][0]["colour"] = "blue"
    with pytest.raises(ValueError):
        HypothesesFile.model_validate(h2)
    t2 = copy.deepcopy(t)
    t2["tests"][0]["requires"] = ["moon_phase"]
    with pytest.raises(KnowledgeError, match="unknown facts"):
        _build(h, t2, p)
    h3 = copy.deepcopy(h)
    h3["hypotheses"][0]["requires"] = ["moon_phase"]
    with pytest.raises(KnowledgeError, match="unknown facts"):
        _build(h3, t, p)


def test_duplicate_ids_rejected():
    h, t, p = _raw()
    h2 = copy.deepcopy(h)
    h2["hypotheses"].append(copy.deepcopy(h2["hypotheses"][0]))
    with pytest.raises(KnowledgeError, match="duplicate"):
        _build(h2, t, p)
    t2 = copy.deepcopy(t)
    t2["tests"].append(copy.deepcopy(t2["tests"][0]))
    with pytest.raises(KnowledgeError, match="duplicate"):
        _build(h, t2, p)


def test_bad_yaml_and_missing_files(tmp_path: Path):
    with pytest.raises(KnowledgeError, match="not found"):
        load_knowledge(tmp_path)
    (tmp_path / "hypotheses.yaml").write_text("hypotheses: [unclosed", encoding="utf-8")
    with pytest.raises(KnowledgeError, match="invalid YAML"):
        load_knowledge(tmp_path)


# ---- the floor ------------------------------------------------------------------------------------------
def test_floor_examples():
    assert apply_floor([1.0, 0.0], 0.01) == pytest.approx([0.99, 0.01])
    assert apply_floor([0.5, 0.5, 0.0, 0.0], 0.01) == pytest.approx([0.49, 0.49, 0.01, 0.01])
    assert apply_floor([0.6, 0.4], 0.01) == pytest.approx([0.6, 0.4])  # untouched
    # Rescaling pushes 0.0101 below the floor: a second round pins it too.
    out = apply_floor([0.9799, 0.0101, 0.01, 0.0], 0.01)
    assert min(out) >= 0.01 - 1e-15 and math.fsum(out) == pytest.approx(1.0)


@pytest.mark.parametrize("bad", [([], 0.01), ([0.5, 0.5], 0.6), ([0.0, 0.0], 0.01)])
def test_floor_rejects_impossible_rows(bad):
    with pytest.raises(ValueError):
        apply_floor(*bad)


@given(
    st.lists(st.floats(min_value=0.0, max_value=1.0), min_size=2, max_size=8).filter(
        lambda xs: sum(xs) > 1e-6
    ),
    st.sampled_from([0.0, 0.001, 0.01, 0.05]),
)
def test_floor_properties(values, floor):
    out = apply_floor(values, floor)
    assert math.fsum(out) == pytest.approx(1.0, abs=1e-12)
    assert min(out) >= floor - 1e-12
    # Order is preserved: a larger input never becomes a smaller output.
    for i in range(len(values)):
        for j in range(len(values)):
            if values[i] > values[j]:
                assert out[i] >= out[j] - 1e-12


def test_os_specific_cost(kb):
    def cost(os_family, test="wifi_signal"):
        return kb.session_model(set(), os_family).tests[test].cost

    assert cost("macos") == 4.5
    assert cost("linux") == cost("windows") == cost(None) == 1.0
    assert cost("macos", "ip_config") == cost(None, "ip_config")


# ---- OS-specific rows ---------------------------------------------------------------------------------------
def test_os_specific_rows(kb):
    def row(os_family, test, hyp):
        m = kb.model_for(os_family)
        return dict(zip(m.tests[test].outcomes, m.tests[test].likelihood[m.index(hyp)], strict=True))

    assert row("windows", "ip_config", "dhcp_failure")["apipa"] > 0.8
    assert row("linux", "ip_config", "dhcp_failure")["none"] > 0.7
    # Rows without an override are shared with the population model.
    assert row("linux", "ping_gateway", "gateway_down") == row(None, "ping_gateway", "gateway_down")
    assert (
        kb.session_model(set(), "linux").tests["ip_config"].likelihood
        != kb.session_model(set()).tests["ip_config"].likelihood
    )


def test_os_override_validation():
    h, t, p = _raw()
    t2 = copy.deepcopy(t)
    t2["tests"][0]["os_likelihoods"] = {"linux": {"nope": {"up": 1.0, "down": 0.0, "inconclusive": 0.0}}}
    with pytest.raises(KnowledgeError, match="overrides unknown hypotheses"):
        _build(h, t2, p)
    t3 = copy.deepcopy(t)
    t3["tests"][0]["os_likelihoods"] = {"linux": {"no_fault": {"up": 0.5, "down": 0.1, "inconclusive": 0.1}}}
    with pytest.raises(KnowledgeError, match=r"linux/no_fault: row sums"):
        _build(h, t3, p)
    t4 = copy.deepcopy(t)
    t4["tests"][0]["os_likelihoods"] = {"amiga": {}}
    with pytest.raises(ValueError):
        TestsFile.model_validate(t4)

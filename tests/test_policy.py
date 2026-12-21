"""Next-test choice and the stopping rule."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from diagnose.engine.belief import Belief
from diagnose.engine.model import Model, make_test
from diagnose.engine.policy import (
    PolicyConfig,
    StopReason,
    best_separated_pair,
    choose_next,
    rank_candidates,
    stop_reason,
)
from tests.conftest import models

SHARP = [[0.95, 0.05], [0.05, 0.95], [0.5, 0.5]]
FLAT = [[0.5, 0.5]] * 3


def _model(**tests) -> Model:
    return Model(("a", "b", "c"), dict(tests))


def test_prefers_informative_test():
    m = _model(
        flat=make_test("flat", ["x", "y"], FLAT, cost=0.1),
        sharp=make_test("sharp", ["x", "y"], SHARP, cost=1.0),
    )
    choice, reason = choose_next(m, Belief.uniform(m.hypotheses), [], [], PolicyConfig())
    assert reason is None and choice is not None
    assert choice.test_id == "sharp"
    assert choice.separates == ("a", "b")


def test_cost_weighting_and_lambda_zero():
    sharp = make_test("sharp", ["x", "y"], SHARP, cost=10.0)
    cheap = make_test("cheap", ["x", "y"], [[0.8, 0.2], [0.2, 0.8], [0.5, 0.5]], cost=0.5)
    m = _model(sharp=sharp, cheap=cheap)
    b = Belief.uniform(m.hypotheses)
    c1, _ = choose_next(m, b, [], [], PolicyConfig(lam=1.0))
    c0, _ = choose_next(m, b, [], [], PolicyConfig(lam=0.0))
    assert c1 is not None and c1.test_id == "cheap"  # information per second
    assert c0 is not None and c0.test_id == "sharp"  # information only


def test_skips_done_prerequisite_and_opt_in_tests():
    m = _model(
        done=make_test("done", ["x", "y"], SHARP),
        needs=make_test("needs", ["x", "y"], SHARP, requires=["target_site"]),
        slow=make_test("slow", ["x", "y"], SHARP, opt_in=True),
        ok=make_test("ok", ["x", "y"], [[0.7, 0.3], [0.3, 0.7], [0.5, 0.5]]),
    )
    b = Belief.uniform(m.hypotheses)
    cands = rank_candidates(m, b, ["done"], [], PolicyConfig())
    assert [c.test_id for c in cands.ranked] == ["ok"]
    cands = rank_candidates(m, b, ["done"], ["target_site"], PolicyConfig(allow_opt_in=True))
    assert {c.test_id for c in cands.ranked} == {"needs", "slow", "ok"}


def test_stops_when_confident():
    m = _model(sharp=make_test("sharp", ["x", "y"], SHARP))
    b = Belief.from_probs(m.hypotheses, [0.95, 0.03, 0.02])
    choice, reason = choose_next(m, b, [], [], PolicyConfig(threshold=0.9))
    assert choice is None and reason is StopReason.CONFIDENT


def test_stops_when_no_informative_test():
    m = _model(flat=make_test("flat", ["x", "y"], FLAT))
    choice, reason = choose_next(m, Belief.uniform(m.hypotheses), [], [], PolicyConfig())
    assert choice is None and reason is StopReason.NO_INFORMATIVE_TEST


def test_stops_when_nothing_left():
    m = _model(sharp=make_test("sharp", ["x", "y"], SHARP))
    choice, reason = choose_next(m, Belief.uniform(m.hypotheses), ["sharp"], [], PolicyConfig())
    assert choice is None and reason is StopReason.NO_INFORMATIVE_TEST


def test_budget_rules():
    m = _model(sharp=make_test("sharp", ["x", "y"], SHARP, cost=5.0))
    b = Belief.uniform(m.hypotheses)
    cfg = PolicyConfig(budget_s=10.0)
    # Spent: stop.
    assert choose_next(m, b, [], [], cfg, elapsed_s=10.0) == (None, StopReason.BUDGET)
    # Not spent, but the only test doesn't fit in what's left: also a budget stop.
    assert choose_next(m, b, [], [], cfg, elapsed_s=6.0) == (None, StopReason.BUDGET)
    choice, _ = choose_next(m, b, [], [], cfg, elapsed_s=4.0)
    assert choice is not None


def test_ties_broken_by_knowledge_base_order():
    t = make_test("first", ["x", "y"], SHARP)
    u = make_test("second", ["x", "y"], SHARP)
    m = _model(first=t, second=u)
    choice, _ = choose_next(m, Belief.uniform(m.hypotheses), [], [], PolicyConfig())
    assert choice is not None and choice.test_id == "first"


def test_best_separated_pair_none_for_flat_or_single():
    flat = make_test("flat", ["x", "y"], FLAT)
    assert best_separated_pair(Belief.uniform("abc"), flat) is None
    one = Model(("a",), {"t": make_test("t", ["x", "y"], [[0.5, 0.5]])})
    assert best_separated_pair(Belief.uniform(one.hypotheses), one.tests["t"]) is None


@pytest.mark.parametrize(
    "kwargs",
    [{"threshold": 0.0}, {"threshold": 1.5}, {"min_ig": -1}, {"budget_s": 0}, {"lam": -0.1}],
)
def test_config_validation(kwargs):
    with pytest.raises(ValueError):
        PolicyConfig(**kwargs)


@given(models(), st.integers(min_value=2, max_value=4))
def test_flat_test_is_never_chosen(model_prior, n_o):
    """A test whose rows are identical for every hypothesis carries no information."""
    model, prior = model_prior
    flat_row = [1.0 / n_o] * n_o
    tests = dict(model.tests)
    tests["flat"] = make_test("flat", [f"o{i}" for i in range(n_o)], [flat_row] * len(prior), cost=1e-3)
    m = Model(model.hypotheses, tests)
    b = Belief.from_probs(m.hypotheses, prior)
    cfg = PolicyConfig(min_ig=0.0, threshold=1.0)
    done: list[str] = []
    for _ in range(len(tests)):
        cands = rank_candidates(m, b, done, [], cfg)
        if cands.best is None or stop_reason(b, cands, 0.0, cfg) is not None:
            break
        flat = next(c for c in cands.ranked if c.test_id == "flat")
        assert flat.ig == 0.0
        if cands.best.ig > 0:
            assert cands.best.test_id != "flat"
        done.append(cands.best.test_id)


def test_cheap_but_useless_tests_are_not_chosen_over_informative_ones():
    """Stop only when NO test is informative; never pick a below-threshold test just because it's cheap."""
    nearly_flat = make_test("nearly_flat", ["x", "y"], [[0.52, 0.48], [0.5, 0.5], [0.5, 0.5]], cost=0.01)
    sharp = make_test("sharp", ["x", "y"], SHARP, cost=20.0)
    m = _model(nearly_flat=nearly_flat, sharp=sharp)
    b = Belief.uniform(m.hypotheses)
    cands = rank_candidates(m, b, [], [], PolicyConfig())
    assert cands.ranked[0].test_id == "nearly_flat"  # best score per second...
    choice, reason = choose_next(m, b, [], [], PolicyConfig())
    assert reason is None and choice is not None
    assert choice.test_id == "sharp"  # ...but its IG is below min_ig, so the informative test runs

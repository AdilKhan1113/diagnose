"""Bayes update in log space: golden values, properties, and underflow behaviour."""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from diagnose.engine.belief import Belief, logsumexp
from tests.conftest import models, np_posterior

TOL = 1e-12


# ---- golden cases (worked by hand in docs/MATH.md) --------------------------------------------------
def test_golden_two_hypotheses_one_test():
    # Prior A = 0.7, B = 0.3. P(x|A) = 0.9, P(x|B) = 0.2. Observe x.
    # P(x) = 0.63 + 0.06 = 0.69  →  P(A|x) = 21/23, P(B|x) = 2/23
    b = Belief.from_probs(["A", "B"], [0.7, 0.3]).update([0.9, 0.2])
    assert b.p("A") == pytest.approx(21 / 23, abs=TOL)
    assert b.p("B") == pytest.approx(2 / 23, abs=TOL)
    # Observe y instead: P(y|A) = 0.1, P(y|B) = 0.8 → P(A|y) = 7/31, P(B|y) = 24/31
    b2 = Belief.from_probs(["A", "B"], [0.7, 0.3]).update([0.1, 0.8])
    assert b2.p("A") == pytest.approx(7 / 31, abs=TOL)
    assert b2.p("B") == pytest.approx(24 / 31, abs=TOL)


def test_golden_three_hypotheses_two_tests():
    # Prior (0.5, 0.3, 0.2); P(x|·) = (0.9, 0.5, 0.1); P(z|·) = (0.2, 0.6, 0.7).
    # Joint ∝ (0.09, 0.09, 0.014) → (45/97, 45/97, 7/97)
    b = Belief.from_probs("ABC", [0.5, 0.3, 0.2]).update([0.9, 0.5, 0.1]).update([0.2, 0.6, 0.7])
    expected = [Fraction(45, 97), Fraction(45, 97), Fraction(7, 97)]
    for got, want in zip(b.probs(), expected, strict=True):
        assert got == pytest.approx(float(want), abs=TOL)


def test_golden_entropy():
    assert Belief.uniform("ABCD").entropy() == pytest.approx(2.0, abs=TOL)
    h = -(0.7 * math.log2(0.7) + 0.3 * math.log2(0.3))
    assert Belief.from_probs("AB", [0.7, 0.3]).entropy() == pytest.approx(h, abs=TOL)
    assert Belief.from_probs("AB", [1.0, 0.0]).entropy() == 0.0


# ---- construction and validation ---------------------------------------------------------------------
def test_from_probs_normalises_and_ranks_deterministically():
    b = Belief.from_probs(["x", "y", "z"], [2.0, 1.0, 1.0])
    assert b.probs() == pytest.approx((0.5, 0.25, 0.25))
    assert b.ranked() == [("x", 0.5), ("y", 0.25), ("z", 0.25)]  # tie keeps input order
    assert b.map_hypothesis() == ("x", 0.5)
    assert b.top(2) == [("x", 0.5), ("y", 0.25)]
    assert b.as_dict()["z"] == pytest.approx(0.25)


@pytest.mark.parametrize(
    "probs",
    [[0.0, 0.0], [-1.0, 2.0], [float("nan"), 1.0]],
)
def test_invalid_priors_rejected(probs):
    with pytest.raises(ValueError):
        Belief.from_probs(["a", "b"], probs)


def test_length_mismatches_rejected():
    with pytest.raises(ValueError):
        Belief.from_probs(["a"], [0.5, 0.5])
    with pytest.raises(ValueError):
        Belief(("a", "b"), (0.0,))
    b = Belief.uniform("ab")
    with pytest.raises(ValueError):
        b.update([0.5])
    with pytest.raises(ValueError):
        b.update_log([0.0])
    with pytest.raises(ValueError):
        b.update([-0.1, 0.5])


def test_update_to_all_zero_is_an_error():
    with pytest.raises(ValueError):
        Belief.uniform("ab").update([0.0, 0.0])


def test_logsumexp():
    assert logsumexp([0.0, 0.0]) == pytest.approx(math.log(2))
    assert logsumexp([-math.inf, -math.inf]) == -math.inf
    assert logsumexp([1000.0, 1000.0]) == pytest.approx(1000.0 + math.log(2))  # no overflow
    with pytest.raises(ValueError):
        logsumexp([])


# ---- underflow: why log space matters ---------------------------------------------------------------
def test_log_space_survives_where_linear_underflows():
    # 400 observations each 1e-3 vs 2e-3 likely: the linear product is 1e-1200 → 0.0 in floating point.
    b = Belief.uniform("AB")
    for _ in range(400):
        b = b.update([1e-3, 2e-3])
    linear = (1e-3) ** 400
    assert linear == 0.0  # demonstrates the problem
    # Exact answer: P(A) = 1 / (1 + 2^400), far below any float but log P(A) is representable.
    assert b.log_p[0] == pytest.approx(-400 * math.log(2), rel=1e-12)
    assert sum(b.probs()) == pytest.approx(1.0, abs=1e-12)


def test_update_log_handles_likelihoods_below_float_range():
    b = Belief.uniform("AB").update_log([-2000.0, -2001.0])
    assert b.p("A") == pytest.approx(1 / (1 + math.exp(-1)), abs=TOL)


# ---- properties -----------------------------------------------------------------------------------------
@given(models(), st.data())
def test_posterior_is_a_distribution(model_prior, data):
    model, prior = model_prior
    b = Belief.from_probs(model.hypotheses, prior)
    for test in model.tests.values():
        o = data.draw(st.sampled_from(test.outcomes))
        b = b.update(test.column(o))
        ps = b.probs()
        assert abs(math.fsum(ps) - 1.0) < 1e-9
        assert all(0.0 <= p <= 1.0 for p in ps)


@given(models(max_tests=2), st.data())
def test_update_order_does_not_matter(model_prior, data):
    model, prior = model_prior
    tests = list(model.tests.values())
    t1, t2 = tests[0], tests[-1]
    o1 = data.draw(st.sampled_from(t1.outcomes))
    o2 = data.draw(st.sampled_from(t2.outcomes))
    b0 = Belief.from_probs(model.hypotheses, prior)
    ab = b0.update(t1.column(o1)).update(t2.column(o2)).probs()
    ba = b0.update(t2.column(o2)).update(t1.column(o1)).probs()
    assert np.allclose(ab, ba, atol=1e-9, rtol=0)


@given(models(), st.data())
def test_log_update_matches_direct_probability_update(model_prior, data):
    model, prior = model_prior
    b = Belief.from_probs(model.hypotheses, prior)
    direct = np.array(prior) / np.sum(prior)
    for test in model.tests.values():
        o = data.draw(st.sampled_from(test.outcomes))
        b = b.update(test.column(o))
        direct = np_posterior(direct, np.array(test.column(o)))
        assert np.allclose(b.probs(), direct, atol=1e-9, rtol=0)

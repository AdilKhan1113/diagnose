"""Entropy and expected information gain: golden values and properties."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from diagnose.engine.infogain import (
    entropy,
    expected_posterior_entropy,
    information_gain,
    posterior,
    predictive,
    score,
    total_variation,
)
from diagnose.engine.model import make_test
from tests.conftest import models, np_entropy, np_mutual_information

TOL = 1e-12


def H(*ps: float) -> float:
    """Entropy written out by hand, independent of the engine."""
    return -sum(p * math.log2(p) for p in ps if p > 0)


# ---- golden cases (docs/MATH.md, "Worked examples") -------------------------------------------------
def test_golden_ig_two_hypotheses():
    t = make_test("t", ["x", "y"], [[0.9, 0.1], [0.2, 0.8]])
    prior = [0.7, 0.3]
    # P(x) = 0.69, P(y) = 0.31; posteriors (21/23, 2/23) and (7/31, 24/31)
    expected = H(0.7, 0.3) - (0.69 * H(21 / 23, 2 / 23) + 0.31 * H(7 / 31, 24 / 31))
    assert predictive(prior, t) == pytest.approx([0.69, 0.31], abs=TOL)
    assert information_gain(prior, t) == pytest.approx(expected, abs=TOL)
    assert information_gain(prior, t) == pytest.approx(0.348298114399151, abs=1e-12)


def test_golden_ig_three_hypotheses():
    t = make_test("t", ["a", "b"], [[0.8, 0.2], [0.8, 0.2], [0.1, 0.9]])
    prior = [1 / 3] * 3
    p_a = 1.7 / 3
    expected = math.log2(3) - (p_a * H(8 / 17, 8 / 17, 1 / 17) + (1 - p_a) * H(2 / 13, 2 / 13, 9 / 13))
    assert information_gain(prior, t) == pytest.approx(expected, abs=TOL)
    assert information_gain(prior, t) == pytest.approx(0.349520513250851, abs=1e-12)


def test_perfect_test_gains_all_uncertainty():
    t = make_test("t", ["a", "b"], [[1.0, 0.0], [0.0, 1.0]])
    assert information_gain([0.5, 0.5], t) == pytest.approx(1.0, abs=TOL)
    assert expected_posterior_entropy([0.5, 0.5], t) == pytest.approx(0.0, abs=TOL)


def test_no_gain_when_already_certain():
    t = make_test("t", ["a", "b"], [[0.9, 0.1], [0.2, 0.8]])
    assert information_gain([1.0, 0.0], t) == 0.0


def test_posterior_rejects_impossible_outcome():
    t = make_test("t", ["a", "b"], [[1.0, 0.0], [1.0, 0.0]])
    with pytest.raises(ValueError):
        posterior([0.5, 0.5], t, 1)


def test_score_and_lambda():
    assert score(1.0, 2.0, lam=1.0) == pytest.approx(0.5)
    assert score(1.0, 2.0, lam=0.0) == pytest.approx(1.0)  # λ = 0 ignores cost
    assert score(1.0, 4.0, lam=0.5) == pytest.approx(0.5)
    with pytest.raises(ValueError):
        score(1.0, 0.0)
    with pytest.raises(ValueError):
        score(1.0, 1.0, lam=-1.0)


def test_total_variation():
    assert total_variation([1, 0], [0, 1]) == 1.0
    assert total_variation([0.5, 0.5], [0.5, 0.5]) == 0.0


def test_entropy_matches_reference():
    assert entropy([0.25] * 4) == pytest.approx(2.0)
    assert entropy([1.0, 0.0]) == 0.0


# ---- properties -----------------------------------------------------------------------------------------
@given(models())
def test_ig_is_never_negative_and_equals_mutual_information(model_prior):
    model, prior = model_prior
    for test in model.tests.values():
        ig = information_gain(prior, test)
        assert ig >= 0.0
        mi = np_mutual_information(np.array(prior), np.array(test.likelihood))
        assert ig == pytest.approx(mi, abs=1e-9)


@given(models())
def test_ig_never_exceeds_prior_entropy(model_prior):
    model, prior = model_prior
    h = np_entropy(np.array(prior))
    for test in model.tests.values():
        assert information_gain(prior, test) <= h + 1e-9


@given(
    st.integers(min_value=2, max_value=6),
    st.lists(st.floats(min_value=0.01, max_value=1.0), min_size=2, max_size=4),
    st.lists(st.floats(min_value=0.01, max_value=1.0), min_size=6, max_size=6),
)
def test_identical_rows_give_zero_ig(n_h, row, prior_raw):
    row = [x / sum(row) for x in row]
    prior = prior_raw[:n_h]
    prior = [p / sum(prior) for p in prior]
    t = make_test("flat", [f"o{i}" for i in range(len(row))], [row] * n_h)
    assert information_gain(prior, t) == 0.0


@given(models())
def test_predictive_is_a_distribution(model_prior):
    model, prior = model_prior
    for test in model.tests.values():
        assert math.fsum(predictive(prior, test)) == pytest.approx(1.0, abs=1e-9)

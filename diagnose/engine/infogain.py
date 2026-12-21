"""Entropy, predicted outcomes and expected information gain.

For a test t with outcomes o and current belief P(h):

    P(o)        = Σ_h P(o | h) P(h)                              (what we expect to see)
    P(h | o)    = P(o | h) P(h) / P(o)                           (Bayes)
    IG(t)       = H(P) − Σ_o P(o) · H(P(· | o))                  (expected entropy reduction, bits)
    score(t)    = IG(t) / cost(t)^λ                              (bits per second when λ = 1)

IG(t) equals the mutual information I(H; O_t) between the hypothesis and the test's outcome, so it is
never negative: on average, looking can't make you more uncertain. tests/test_infogain.py checks both
facts against an independent implementation.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from diagnose.engine.model import TestModel

# Differences smaller than this are floating-point noise, not information.
_IG_EPS = 1e-12


def entropy(probs: Sequence[float]) -> float:
    """Shannon entropy in bits. Zero-probability terms contribute nothing (lim p→0 of p log p = 0)."""
    return -math.fsum(p * math.log2(p) for p in probs if p > 0.0)


def predictive(probs: Sequence[float], test: TestModel) -> list[float]:
    """P(o) for every outcome of `test` under the belief `probs`."""
    n_out = len(test.outcomes)
    return [math.fsum(probs[h] * test.likelihood[h][o] for h in range(len(probs))) for o in range(n_out)]


def posterior(probs: Sequence[float], test: TestModel, outcome_index: int) -> list[float]:
    """P(h | o) in linear space. Used for look-ahead; real updates go through Belief (log space)."""
    joint = [probs[h] * test.likelihood[h][outcome_index] for h in range(len(probs))]
    z = math.fsum(joint)
    if z <= 0.0:
        raise ValueError(f"outcome {test.outcomes[outcome_index]!r} has zero predicted probability")
    return [j / z for j in joint]


def expected_posterior_entropy(probs: Sequence[float], test: TestModel) -> float:
    """Σ_o P(o) · H(P(· | o)): the uncertainty we expect to have left after running `test`."""
    total = []
    for o, p_o in enumerate(predictive(probs, test)):
        if p_o <= 0.0:
            continue
        total.append(p_o * entropy(posterior(probs, test, o)))
    return math.fsum(total)


def information_gain(probs: Sequence[float], test: TestModel) -> float:
    """Expected information gain of `test` in bits (never negative)."""
    ig = entropy(probs) - expected_posterior_entropy(probs, test)
    if ig < -1e-9:  # a genuine negative would be a bug, not rounding
        raise ArithmeticError(f"negative information gain {ig} for test {test.id!r}")
    return ig if ig > _IG_EPS else 0.0


def score(ig: float, cost: float, lam: float = 1.0) -> float:
    """Information gain per unit cost: IG / cost^λ. λ = 0 ignores cost entirely."""
    if cost <= 0.0:
        raise ValueError("cost must be positive")
    if lam < 0.0:
        raise ValueError("lambda must be non-negative")
    return ig / math.pow(cost, lam)


def total_variation(p: Sequence[float], q: Sequence[float]) -> float:
    """Half the L1 distance between two outcome distributions (0 = identical, 1 = disjoint)."""
    return 0.5 * math.fsum(abs(a - b) for a, b in zip(p, q, strict=True))

"""The belief state: a probability for every hypothesis, stored as normalised log-probabilities.

Bayes' theorem for one observation o of test t:

    P(h | o) = P(o | h) · P(h) / Σ_h' P(o | h') · P(h')

In log space this is   log P(h | o) = log P(o | h) + log P(h) − logsumexp_h'(log P(o | h') + log P(h'))

Working in logs keeps tiny probabilities representable after many updates (a product of many numbers
below 1 underflows to 0.0 in floating point; a sum of their logs does not), and log-sum-exp subtracts
the maximum before exponentiating so the normaliser never overflows or underflows.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

LOG2 = math.log(2.0)


def logsumexp(xs: Sequence[float]) -> float:
    """log(Σ exp(x)) computed stably: m + log(Σ exp(x − m)) with m = max(x)."""
    if not xs:
        raise ValueError("logsumexp of an empty sequence")
    m = max(xs)
    if m == -math.inf:
        return -math.inf
    return m + math.log(math.fsum(math.exp(x - m) for x in xs))


@dataclass(frozen=True)
class Belief:
    """An immutable distribution over hypotheses. Updates return a new Belief."""

    hypotheses: tuple[str, ...]
    log_p: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.hypotheses) != len(self.log_p):
            raise ValueError("hypotheses and log_p must have the same length")

    # ---- construction -------------------------------------------------------------------------
    @classmethod
    def from_probs(cls, hypotheses: Sequence[str], probs: Sequence[float]) -> Belief:
        """Build from (unnormalised, non-negative) weights. At least one must be positive."""
        if len(hypotheses) != len(probs):
            raise ValueError("hypotheses and probs must have the same length")
        if any(p < 0 or math.isnan(p) for p in probs):
            raise ValueError("probabilities must be non-negative numbers")
        logs = [math.log(p) if p > 0 else -math.inf for p in probs]
        return cls._normalised(tuple(hypotheses), logs)

    @classmethod
    def from_mapping(cls, hypotheses: Sequence[str], priors: Mapping[str, float]) -> Belief:
        return cls.from_probs(hypotheses, [priors[h] for h in hypotheses])

    @classmethod
    def uniform(cls, hypotheses: Sequence[str]) -> Belief:
        return cls.from_probs(hypotheses, [1.0] * len(hypotheses))

    @classmethod
    def _normalised(cls, hypotheses: tuple[str, ...], logs: Sequence[float]) -> Belief:
        z = logsumexp(logs)
        if z == -math.inf:
            raise ValueError("cannot normalise: every hypothesis has probability zero")
        return cls(hypotheses, tuple(x - z for x in logs))

    # ---- Bayes update ---------------------------------------------------------------------------
    def update(self, likelihoods: Sequence[float]) -> Belief:
        """Posterior after an observation with P(o | h) = likelihoods[h] (in hypothesis order)."""
        if len(likelihoods) != len(self.log_p):
            raise ValueError("one likelihood per hypothesis is required")
        logs = []
        for lp, lik in zip(self.log_p, likelihoods, strict=True):
            if lik < 0 or math.isnan(lik):
                raise ValueError("likelihoods must be non-negative numbers")
            logs.append(lp + (math.log(lik) if lik > 0 else -math.inf))
        return Belief._normalised(self.hypotheses, logs)

    def update_log(self, log_likelihoods: Sequence[float]) -> Belief:
        """Same as `update` but with log P(o | h) given directly (no underflow even for 1e-400)."""
        if len(log_likelihoods) != len(self.log_p):
            raise ValueError("one likelihood per hypothesis is required")
        logs = [a + b for a, b in zip(self.log_p, log_likelihoods, strict=True)]
        return Belief._normalised(self.hypotheses, logs)

    # ---- views ----------------------------------------------------------------------------------
    def probs(self) -> tuple[float, ...]:
        return tuple(math.exp(x) for x in self.log_p)

    def as_dict(self) -> dict[str, float]:
        return dict(zip(self.hypotheses, self.probs(), strict=True))

    def p(self, hypothesis: str) -> float:
        return math.exp(self.log_p[self.hypotheses.index(hypothesis)])

    def ranked(self) -> list[tuple[str, float]]:
        """Hypotheses by descending probability; ties keep knowledge-base order (deterministic)."""
        pairs = list(zip(self.hypotheses, self.probs(), strict=True))
        order = sorted(range(len(pairs)), key=lambda i: (-pairs[i][1], i))
        return [pairs[i] for i in order]

    def top(self, k: int = 1) -> list[tuple[str, float]]:
        return self.ranked()[:k]

    def map_hypothesis(self) -> tuple[str, float]:
        """The maximum a posteriori hypothesis and its probability."""
        return self.ranked()[0]

    def entropy(self) -> float:
        """Shannon entropy in bits: H(P) = −Σ P(h) log₂ P(h)."""
        return -math.fsum(math.exp(lp) * lp for lp in self.log_p if lp > -math.inf) / LOG2

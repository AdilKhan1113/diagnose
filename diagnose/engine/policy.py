"""Choosing the next test and deciding when to stop.

Next test: among the tests still allowed whose IG is at least min_ig, pick the highest IG(t) / cost(t)^λ.
(A test below min_ig isn't worth running however cheap it is.)
A test is allowed when it hasn't run yet, its prerequisites hold, it isn't an opt-in test the user hasn't
allowed, and its expected cost fits in the remaining time budget.

Stop when any of these is true:
  1. the most likely hypothesis has posterior ≥ threshold (default 0.90)          → CONFIDENT
  2. no allowed test has IG ≥ min_ig (default 0.05 bits), or none is left          → NO_INFORMATIVE_TEST
  3. the time budget is spent, or every remaining test is too slow for what's left → BUDGET
"""

from __future__ import annotations

import itertools
from collections.abc import Collection
from dataclasses import dataclass, field
from enum import StrEnum

from diagnose.engine.belief import Belief
from diagnose.engine.infogain import information_gain, score, total_variation
from diagnose.engine.model import Model, TestModel


@dataclass(frozen=True)
class PolicyConfig:
    threshold: float = 0.90
    min_ig: float = 0.05
    budget_s: float = 60.0
    lam: float = 1.0
    allow_opt_in: bool = False

    def __post_init__(self) -> None:
        if not 0.0 < self.threshold <= 1.0:
            raise ValueError("threshold must be in (0, 1]")
        if self.min_ig < 0.0:
            raise ValueError("min_ig must be non-negative")
        if self.budget_s <= 0.0:
            raise ValueError("budget must be positive")
        if self.lam < 0.0:
            raise ValueError("lambda must be non-negative")


class StopReason(StrEnum):
    CONFIDENT = "confident"
    NO_INFORMATIVE_TEST = "no_informative_test"
    BUDGET = "budget"


@dataclass(frozen=True)
class Candidate:
    test_id: str
    ig: float
    cost: float
    score: float


@dataclass(frozen=True)
class Candidates:
    """Ranked allowed tests, plus the ones skipped only because of the time budget."""

    ranked: tuple[Candidate, ...]
    over_budget: tuple[str, ...] = field(default_factory=tuple)

    @property
    def best(self) -> Candidate | None:
        return self.ranked[0] if self.ranked else None


@dataclass(frozen=True)
class Choice:
    test_id: str
    ig: float
    cost: float
    score: float
    ranking: tuple[Candidate, ...]
    separates: tuple[str, str] | None


def is_allowed(test: TestModel, done: Collection[str], facts: Collection[str], allow_opt_in: bool) -> bool:
    if test.id in done:
        return False
    if test.opt_in and not allow_opt_in:
        return False
    return test.requires.issubset(facts)


def rank_candidates(
    model: Model,
    belief: Belief,
    done: Collection[str],
    facts: Collection[str],
    config: PolicyConfig,
    elapsed_s: float = 0.0,
) -> Candidates:
    probs = belief.probs()
    remaining = config.budget_s - elapsed_s
    ranked: list[tuple[float, int, Candidate]] = []
    over_budget: list[str] = []
    for order, (tid, test) in enumerate(model.tests.items()):
        if not is_allowed(test, done, facts, config.allow_opt_in):
            continue
        if test.cost > remaining:
            over_budget.append(tid)
            continue
        ig = information_gain(probs, test)
        sc = score(ig, test.cost, config.lam)
        # Sort by score, then IG, then knowledge-base order, so ties are broken deterministically.
        ranked.append((sc, order, Candidate(tid, ig, test.cost, sc)))
    ranked.sort(key=lambda x: (-x[0], -x[2].ig, x[1]))
    return Candidates(tuple(c for _, _, c in ranked), tuple(over_budget))


def stop_reason(
    belief: Belief, candidates: Candidates, elapsed_s: float, config: PolicyConfig
) -> StopReason | None:
    _, top_p = belief.map_hypothesis()
    if top_p >= config.threshold:
        return StopReason.CONFIDENT
    if elapsed_s >= config.budget_s:
        return StopReason.BUDGET
    if not candidates.ranked:
        return StopReason.BUDGET if candidates.over_budget else StopReason.NO_INFORMATIVE_TEST
    if max(c.ig for c in candidates.ranked) < config.min_ig:
        return StopReason.NO_INFORMATIVE_TEST
    return None


def best_separated_pair(belief: Belief, test: TestModel, top_n: int = 6) -> tuple[str, str] | None:
    """The pair of likely hypotheses this test tells apart best.

    Weight of a pair = P(a) · P(b) · TV(P(·|a), P(·|b)): both must be plausible and the test must
    predict different outcomes for them. Used only to explain choices in plain English.
    """
    ranked = belief.ranked()[:top_n]
    if len(ranked) < 2:
        return None
    idx = {h: i for i, h in enumerate(belief.hypotheses)}
    best: tuple[float, tuple[str, str]] | None = None
    for (a, pa), (b, pb) in itertools.combinations(ranked, 2):
        w = pa * pb * total_variation(test.likelihood[idx[a]], test.likelihood[idx[b]])
        if best is None or w > best[0]:
            best = (w, (a, b))
    if best is None or best[0] <= 0.0:
        return None
    return best[1]


def choose_next(
    model: Model,
    belief: Belief,
    done: Collection[str],
    facts: Collection[str],
    config: PolicyConfig,
    elapsed_s: float = 0.0,
) -> tuple[Choice | None, StopReason | None]:
    """Either the next test to run, or the reason to stop (exactly one of the two is not None)."""
    cands = rank_candidates(model, belief, done, facts, config, elapsed_s)
    reason = stop_reason(belief, cands, elapsed_s, config)
    if reason is not None:
        return None, reason
    # Tests below min_ig aren't worth running however cheap they are; choose among the informative ones.
    best = next(c for c in cands.ranked if c.ig >= config.min_ig)
    test = model.tests[best.test_id]
    return (
        Choice(
            test_id=best.test_id,
            ig=best.ig,
            cost=best.cost,
            score=best.score,
            ranking=cands.ranked,
            separates=best_separated_pair(belief, test),
        ),
        None,
    )

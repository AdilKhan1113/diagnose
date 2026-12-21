"""Synthetic diagnosis cases: a true cause plus one sampled outcome for every test."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from diagnose.knowledge.loader import KnowledgeBase
from diagnose.knowledge.models import OsFamily

SIM_TARGET = "shop.example"
# Rough share of machines seen by first-line IT support. Only matters for the few OS-specific rows.
OS_MIX: dict[OsFamily, float] = {"windows": 0.70, "macos": 0.20, "linux": 0.10}


@dataclass(frozen=True)
class Case:
    index: int
    truth: str
    target: str | None
    outcomes: dict[str, str]  # an outcome for every test that can run in this case
    os: OsFamily = "windows"

    @property
    def facts(self) -> frozenset[str]:
        return frozenset({"target_site"} if self.target else ())


def generate_cases(
    kb: KnowledgeBase,
    n: int,
    seed: int,
    p_target: float = 0.3,
    noise: float = 0.0,
    os_mix: dict[OsFamily, float] | None = None,
) -> list[Case]:
    """Sample `n` cases.

    For each case: pick an operating system from `os_mix`, decide whether the user named a site (probability `p_target`), sample the true cause
    from the priors over the hypotheses that apply, then sample every test's outcome from that cause's
    likelihood row for that OS. With `noise` > 0, each outcome is independently replaced, with that probability, by
    an outcome drawn uniformly at random: a crude stand-in for flaky tools and odd networks that the
    model doesn't know about.

    Every strategy is run on the same cases, so differences between strategies aren't sampling luck.
    """
    if not 0.0 <= p_target <= 1.0 or not 0.0 <= noise <= 1.0:
        raise ValueError("p_target and noise must be probabilities")
    rng = np.random.default_rng(seed)
    mix = os_mix or OS_MIX
    os_names = list(mix)
    os_p = np.array([mix[o] for o in os_names]) / sum(mix.values())
    cases = []
    for i in range(n):
        os_family: OsFamily = os_names[int(rng.choice(len(os_names), p=os_p))]
        model = kb.model_for(os_family)
        target = SIM_TARGET if rng.random() < p_target else None
        facts = frozenset({"target_site"} if target else ())
        priors = kb.session_priors(facts)
        hyps = list(priors)
        truth = hyps[int(rng.choice(len(hyps), p=np.array([priors[h] for h in hyps])))]
        h_idx = model.index(truth)
        outcomes: dict[str, str] = {}
        for tid, test in model.tests.items():
            if not test.requires.issubset(facts):
                continue
            row = np.array(test.likelihood[h_idx])
            o = int(rng.choice(len(row), p=row / row.sum()))
            if noise > 0 and rng.random() < noise:
                o = int(rng.integers(len(row)))
            outcomes[tid] = test.outcomes[o]
        cases.append(Case(index=i, truth=truth, target=target, outcomes=outcomes, os=os_family))
    return cases

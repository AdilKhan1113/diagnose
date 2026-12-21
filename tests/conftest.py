from __future__ import annotations

import os

import numpy as np
import pytest
from hypothesis import settings
from hypothesis import strategies as st

from diagnose.engine.model import Model, TestModel, make_test
from diagnose.knowledge import KnowledgeBase, load_knowledge

settings.register_profile("ci", max_examples=200, deadline=None)
settings.register_profile("dev", max_examples=100, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))


@pytest.fixture(scope="session")
def kb() -> KnowledgeBase:
    return load_knowledge()


# ---- independent numpy reference implementation ----------------------------------------------------
# Written separately from diagnose.engine so the property tests compare two implementations of the
# same formulas rather than the code with itself.
def np_posterior(prior: np.ndarray, lik_col: np.ndarray) -> np.ndarray:
    joint = prior * lik_col
    return joint / joint.sum()


def np_entropy(p: np.ndarray) -> float:
    p = p[p > 0]
    return float(-(p * np.log2(p)).sum())


def np_mutual_information(prior: np.ndarray, table: np.ndarray) -> float:
    """I(H; O) = Σ_h Σ_o P(h) P(o|h) log2( P(o|h) / P(o) )."""
    joint = prior[:, None] * table
    p_o = joint.sum(axis=0)
    mask = joint > 0
    ratio = np.where(mask, table / np.where(p_o > 0, p_o, 1.0)[None, :], 1.0)
    return float((joint[mask] * np.log2(ratio[mask])).sum())


# ---- hypothesis strategies ------------------------------------------------------------------------
def _dist(n: int, low: float = 0.001) -> st.SearchStrategy[list[float]]:
    return st.lists(st.floats(min_value=low, max_value=1.0), min_size=n, max_size=n).map(
        lambda xs: [x / sum(xs) for x in xs]
    )


@st.composite
def models(draw: st.DrawFn, max_h: int = 6, max_tests: int = 4) -> tuple[Model, list[float]]:
    n_h = draw(st.integers(min_value=2, max_value=max_h))
    hyps = tuple(f"h{i}" for i in range(n_h))
    n_t = draw(st.integers(min_value=1, max_value=max_tests))
    tests: dict[str, TestModel] = {}
    for t in range(n_t):
        n_o = draw(st.integers(min_value=2, max_value=4))
        rows = [draw(_dist(n_o)) for _ in range(n_h)]
        cost = draw(st.floats(min_value=0.1, max_value=10.0))
        tests[f"t{t}"] = make_test(f"t{t}", [f"o{i}" for i in range(n_o)], rows, cost=cost)
    prior = draw(_dist(n_h))
    return Model(hyps, tests), prior


@pytest.fixture(autouse=True)
def _fresh_lookup_memory():
    """netguard remembers recent lookups for a few seconds; tests must not see each other's."""
    from diagnose.probes import netguard

    netguard._recent.clear()
    yield
    netguard._recent.clear()

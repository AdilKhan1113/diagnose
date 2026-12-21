"""The engine's index-based model: construction checks and restriction."""

from __future__ import annotations

import pytest

from diagnose.engine.model import Model, make_test


def test_model_validation():
    t = make_test("t", ["x", "y"], [[0.5, 0.5], [0.9, 0.1]])
    with pytest.raises(ValueError, match="at least one"):
        Model((), {})
    with pytest.raises(ValueError, match="unique"):
        Model(("a", "a"), {"t": t})
    with pytest.raises(ValueError, match="rows"):
        Model(("a", "b", "c"), {"t": t})
    bad = make_test("bad", ["x", "y"], [[0.5, 0.5], [1.0]])
    with pytest.raises(ValueError, match="width"):
        Model(("a", "b"), {"bad": bad})


def test_column_and_outcome_lookup():
    t = make_test("t", ["x", "y"], [[0.5, 0.5], [0.9, 0.1]])
    assert t.column("x") == (0.5, 0.9)
    with pytest.raises(ValueError, match="no outcome"):
        t.outcome_index("z")


def test_restrict_keeps_rows_for_kept_hypotheses():
    t = make_test("t", ["x", "y"], [[0.5, 0.5], [0.9, 0.1], [0.2, 0.8]], requires=["target_site"])
    m = Model(("a", "b", "c"), {"t": t}).restrict(["a", "c"])
    assert m.hypotheses == ("a", "c")
    assert m.tests["t"].likelihood == ((0.5, 0.5), (0.2, 0.8))
    assert m.tests["t"].requires == frozenset({"target_site"})
    assert m.index("c") == 1

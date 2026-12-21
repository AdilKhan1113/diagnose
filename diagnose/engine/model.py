"""The engine's view of the knowledge base: plain, immutable, index-based structures.

The YAML loader (diagnose.knowledge) validates the files and builds a `Model`. The engine never reads
YAML and never sees fix text: it only needs hypothesis ids, test outcomes, costs and likelihoods.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class TestModel:
    """One test: its outcomes, cost and likelihood table P(outcome | hypothesis).

    `likelihood[h][o]` is P(outcomes[o] | hypotheses[h]) in the order of the owning Model.
    """

    __test__ = False  # stop pytest from trying to collect this class

    id: str
    outcomes: tuple[str, ...]
    cost: float
    likelihood: tuple[tuple[float, ...], ...]
    requires: frozenset[str] = field(default_factory=frozenset)
    opt_in: bool = False

    def outcome_index(self, outcome: str) -> int:
        try:
            return self.outcomes.index(outcome)
        except ValueError as exc:
            raise ValueError(f"test {self.id!r} has no outcome {outcome!r}") from exc

    def column(self, outcome: str) -> tuple[float, ...]:
        """P(outcome | h) for every hypothesis h, in model order."""
        o = self.outcome_index(outcome)
        return tuple(row[o] for row in self.likelihood)


@dataclass(frozen=True)
class Model:
    """Hypotheses plus the tests that can discriminate between them."""

    hypotheses: tuple[str, ...]
    tests: Mapping[str, TestModel]

    def __post_init__(self) -> None:
        n = len(self.hypotheses)
        if n == 0:
            raise ValueError("a model needs at least one hypothesis")
        if len(set(self.hypotheses)) != n:
            raise ValueError("hypothesis ids must be unique")
        for t in self.tests.values():
            if len(t.likelihood) != n:
                raise ValueError(f"test {t.id!r} has {len(t.likelihood)} rows, expected {n}")
            for row in t.likelihood:
                if len(row) != len(t.outcomes):
                    raise ValueError(f"test {t.id!r} has a row of the wrong width")

    def index(self, hypothesis: str) -> int:
        return self.hypotheses.index(hypothesis)

    def restrict(self, keep: Iterable[str]) -> Model:
        """A model over a subset of hypotheses (used when a hypothesis's requirements aren't met).

        Likelihood rows are per-hypothesis distributions, so dropping rows needs no renormalisation.
        """
        keep_set = set(keep)
        idx = [i for i, h in enumerate(self.hypotheses) if h in keep_set]
        hyps = tuple(self.hypotheses[i] for i in idx)
        tests = {
            tid: TestModel(
                id=t.id,
                outcomes=t.outcomes,
                cost=t.cost,
                likelihood=tuple(t.likelihood[i] for i in idx),
                requires=t.requires,
                opt_in=t.opt_in,
            )
            for tid, t in self.tests.items()
        }
        return Model(hypotheses=hyps, tests=tests)


def make_test(
    test_id: str,
    outcomes: Sequence[str],
    rows: Sequence[Sequence[float]],
    cost: float = 1.0,
    requires: Iterable[str] = (),
    opt_in: bool = False,
) -> TestModel:
    """Convenience constructor used by tests and the simulator."""
    return TestModel(
        id=test_id,
        outcomes=tuple(outcomes),
        cost=cost,
        likelihood=tuple(tuple(float(x) for x in r) for r in rows),
        requires=frozenset(requires),
        opt_in=opt_in,
    )

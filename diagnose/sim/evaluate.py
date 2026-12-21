"""Run strategies over cases and compute comparable metrics."""

from __future__ import annotations

import statistics
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from diagnose.knowledge.loader import KnowledgeBase
from diagnose.sim.cases import Case
from diagnose.sim.strategies import Strategy, StrategyResult


@dataclass
class Metrics:
    name: str
    n: int = 0
    top1: int = 0
    top3: int = 0
    tests: list[int] = field(default_factory=list)
    seconds: list[float] = field(default_factory=list)
    per_truth: Counter[str] = field(default_factory=Counter)
    per_truth_correct: Counter[str] = field(default_factory=Counter)
    confusion: Counter[tuple[str, str]] = field(default_factory=Counter)  # (truth, predicted)
    wall_s: float = 0.0
    confident: int = 0
    confident_known: int = 0
    confident_correct: int = 0
    unsure_correct: int = 0

    def add(self, case: Case, res: StrategyResult) -> None:
        guess = res.ranked[0]
        self.n += 1
        self.top1 += guess == case.truth
        self.top3 += case.truth in res.ranked[:3]
        self.tests.append(len(res.tests))
        self.seconds.append(res.seconds)
        self.per_truth[case.truth] += 1
        self.per_truth_correct[case.truth] += guess == case.truth
        self.confusion[(case.truth, guess)] += 1
        if res.confident is not None:
            self.confident_known += 1
            self.confident += res.confident
            if res.confident:
                self.confident_correct += guess == case.truth
            else:
                self.unsure_correct += guess == case.truth

    # ---- summaries ------------------------------------------------------------------------------
    @property
    def top1_rate(self) -> float:
        return self.top1 / self.n if self.n else 0.0

    @property
    def top3_rate(self) -> float:
        return self.top3 / self.n if self.n else 0.0

    @property
    def mean_tests(self) -> float:
        return statistics.fmean(self.tests) if self.tests else 0.0

    @property
    def mean_seconds(self) -> float:
        return statistics.fmean(self.seconds) if self.seconds else 0.0

    @property
    def confident_share(self) -> float | None:
        return self.confident / self.confident_known if self.confident_known else None

    @property
    def accuracy_when_confident(self) -> float | None:
        return self.confident_correct / self.confident if self.confident else None

    @property
    def accuracy_when_unsure(self) -> float | None:
        unsure = self.confident_known - self.confident
        return self.unsure_correct / unsure if unsure else None

    def accuracy_for(self, truth: str) -> float | None:
        n = self.per_truth[truth]
        return self.per_truth_correct[truth] / n if n else None

    def top_confusions(self, k: int = 5) -> list[tuple[str, str, int]]:
        wrong = [(t, p, c) for (t, p), c in self.confusion.items() if t != p]
        return sorted(wrong, key=lambda x: (-x[2], x[0], x[1]))[:k]


def evaluate(
    kb: KnowledgeBase, cases: Sequence[Case], strategies: Mapping[str, Strategy]
) -> dict[str, Metrics]:
    out: dict[str, Metrics] = {}
    for name, strategy in strategies.items():
        m = Metrics(name)
        start = time.perf_counter()
        for case in cases:
            m.add(case, strategy(kb, case))
        m.wall_s = time.perf_counter() - start
        out[name] = m
    return out

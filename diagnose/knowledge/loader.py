"""Load, validate and assemble the knowledge base.

Checks performed on load (any failure raises KnowledgeError naming the file and the problem):
  * each file matches its schema (unknown fields are errors, so typos don't pass silently)
  * every test has a likelihood row for every hypothesis and nothing else
  * every row names exactly the test's outcomes, has values in [0, 1] and sums to 1 (±1e-6)
  * every hypothesis has a positive prior, and every prior belongs to a hypothesis
  * `requires` only names session facts the engine knows about

Then the probability floor is applied to every row (see `apply_floor`).
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from diagnose.engine.model import Model, TestModel
from diagnose.knowledge.models import (
    OS_FAMILIES,
    DiagnosticTest,
    HypothesesFile,
    Hypothesis,
    OsFamily,
    PriorsFile,
    TestsFile,
)
from diagnose.paths import knowledge_dir

DEFAULT_FLOOR = 0.01
ROW_TOLERANCE = 1e-6
# Session facts a test or hypothesis may require. Kept explicit so a typo in YAML is caught.
KNOWN_FACTS = frozenset({"target_site"})


class KnowledgeError(ValueError):
    """The knowledge base is invalid. The message says which file and what is wrong."""


def apply_floor(values: Sequence[float], floor: float = DEFAULT_FLOOR) -> list[float]:
    """Raise every probability below `floor` to `floor`, rescaling the others so the row sums to 1.

    The values that were raised stay exactly at the floor; the rest keep their relative proportions.
    Rescaling can push another value below the floor, so this repeats until stable (at most n rounds).
    Rows already at or above the floor everywhere are returned normalised and otherwise unchanged.
    """
    n = len(values)
    if n == 0:
        raise ValueError("empty row")
    if floor < 0 or n * floor > 1.0 + 1e-12:
        raise ValueError(f"a floor of {floor} is impossible for {n} outcomes")
    total = math.fsum(values)
    if total <= 0:
        raise ValueError("row has no probability mass")
    base = [v / total for v in values]
    pinned = [False] * n
    out = list(base)
    while True:
        newly = [i for i in range(n) if not pinned[i] and out[i] < floor]
        if not newly:
            return out
        for i in newly:
            pinned[i] = True
        free = math.fsum(base[i] for i in range(n) if not pinned[i])
        scale = (1.0 - floor * sum(pinned)) / free if free > 0 else 0.0
        out = [floor if pinned[i] else base[i] * scale for i in range(n)]


@dataclass(frozen=True)
class KnowledgeBase:
    hypotheses: tuple[Hypothesis, ...]
    tests: tuple[DiagnosticTest, ...]
    priors: Mapping[str, float]
    model: Model  # the population model: likelihoods averaged over operating systems
    os_models: Mapping[OsFamily, Model]  # the same, with each OS's overrides applied
    floor: float
    source: Path

    # ---- lookups --------------------------------------------------------------------------------
    def hypothesis(self, hypothesis_id: str) -> Hypothesis:
        for h in self.hypotheses:
            if h.id == hypothesis_id:
                return h
        raise KeyError(hypothesis_id)

    def test(self, test_id: str) -> DiagnosticTest:
        for t in self.tests:
            if t.id == test_id:
                return t
        raise KeyError(test_id)

    @property
    def hypothesis_ids(self) -> tuple[str, ...]:
        return tuple(h.id for h in self.hypotheses)

    @property
    def test_ids(self) -> tuple[str, ...]:
        return tuple(t.id for t in self.tests)

    # ---- per-session views ----------------------------------------------------------------------
    def applicable_hypotheses(self, facts: Collection[str]) -> tuple[str, ...]:
        return tuple(h.id for h in self.hypotheses if set(h.requires).issubset(facts))

    def model_for(self, os_family: OsFamily | None) -> Model:
        return self.os_models.get(os_family, self.model) if os_family else self.model

    def session_model(self, facts: Collection[str], os_family: OsFamily | None = None) -> Model:
        return self.model_for(os_family).restrict(self.applicable_hypotheses(facts))

    def session_priors(
        self, facts: Collection[str], priors: Mapping[str, float] | None = None
    ) -> dict[str, float]:
        """Priors over the applicable hypotheses only, renormalised to sum to 1."""
        source = priors if priors is not None else self.priors
        keep = self.applicable_hypotheses(facts)
        z = math.fsum(source[h] for h in keep)
        return {h: source[h] / z for h in keep}


# ------------------------------------------------------------------------------------------------
def _read_yaml(path: Path) -> Any:
    try:
        with path.open(encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    except FileNotFoundError as exc:
        raise KnowledgeError(f"{path}: file not found") from exc
    except yaml.YAMLError as exc:
        raise KnowledgeError(f"{path}: invalid YAML: {exc}") from exc


def _parse[M: (HypothesesFile, TestsFile, PriorsFile)](path: Path, model: type[M]) -> M:
    try:
        return model.model_validate(_read_yaml(path))
    except ValidationError as exc:
        raise KnowledgeError(f"{path}: {exc}") from exc


def build_knowledge(
    hyp_file: HypothesesFile,
    tests_file: TestsFile,
    priors_file: PriorsFile,
    floor: float = DEFAULT_FLOOR,
    source: Path = Path("<memory>"),
) -> KnowledgeBase:
    hyps = tuple(hyp_file.hypotheses)
    ids = [h.id for h in hyps]
    if len(set(ids)) != len(ids):
        raise KnowledgeError(f"{source}/hypotheses.yaml: duplicate hypothesis ids")
    for h in hyps:
        unknown = set(h.requires) - KNOWN_FACTS
        if unknown:
            raise KnowledgeError(f"hypotheses.yaml: {h.id} requires unknown facts {sorted(unknown)}")

    # Priors: exactly the hypotheses, all positive, normalised.
    pri = priors_file.priors
    if set(pri) != set(ids):
        missing, extra = set(ids) - set(pri), set(pri) - set(ids)
        raise KnowledgeError(f"priors.yaml: missing {sorted(missing)}, unknown {sorted(extra)}")
    if any(not (v > 0 and math.isfinite(v)) for v in pri.values()):
        raise KnowledgeError("priors.yaml: every prior must be a positive number")
    z = math.fsum(pri.values())
    priors = {h: pri[h] / z for h in ids}

    tests = tuple(tests_file.tests)
    tids = [t.id for t in tests]
    if len(set(tids)) != len(tids):
        raise KnowledgeError("tests.yaml: duplicate test ids")

    def check_row(where: str, row: Mapping[str, float], outcomes: Sequence[str]) -> list[float]:
        if set(row) != set(outcomes):
            raise KnowledgeError(f"{where}: outcomes {sorted(row)} don't match {sorted(outcomes)}")
        values = [row[o] for o in outcomes]
        if any(not (0.0 <= v <= 1.0) for v in values):
            raise KnowledgeError(f"{where}: probabilities must be in [0, 1]")
        total = math.fsum(values)
        if abs(total - 1.0) > ROW_TOLERANCE:
            raise KnowledgeError(f"{where}: row sums to {total:.6f}, not 1")
        return apply_floor(values, floor)

    test_models: dict[str, TestModel] = {}
    os_tests: dict[OsFamily, dict[str, TestModel]] = {os_name: {} for os_name in OS_FAMILIES}
    for t in tests:
        where = f"tests.yaml: {t.id}"
        unknown = set(t.requires) - KNOWN_FACTS
        if unknown:
            raise KnowledgeError(f"{where}: requires unknown facts {sorted(unknown)}")
        if set(t.likelihoods) != set(ids):
            missing, extra = set(ids) - set(t.likelihoods), set(t.likelihoods) - set(ids)
            raise KnowledgeError(
                f"{where}: likelihood rows missing {sorted(missing)}, unknown {sorted(extra)}"
            )
        if len(t.outcomes) * floor > 1:
            raise KnowledgeError(f"{where}: too many outcomes for a floor of {floor}")
        rows = [tuple(check_row(f"{where}/{hid}", t.likelihoods[hid], t.outcomes)) for hid in ids]

        def make(
            rows_: list[tuple[float, ...]], os_: OsFamily | None = None, t: DiagnosticTest = t
        ) -> TestModel:
            return TestModel(
                id=t.id,
                outcomes=tuple(t.outcomes),
                cost=t.os_cost.get(os_, t.cost) if os_ else t.cost,
                likelihood=tuple(rows_),
                requires=frozenset(t.requires),
                opt_in=t.opt_in,
            )

        test_models[t.id] = make(rows)
        for os_name in OS_FAMILIES:
            overrides = t.os_likelihoods.get(os_name, {})
            unknown_h = set(overrides) - set(ids)
            if unknown_h:
                raise KnowledgeError(f"{where}: {os_name} overrides unknown hypotheses {sorted(unknown_h)}")
            os_rows = [
                tuple(check_row(f"{where}/{os_name}/{hid}", overrides[hid], t.outcomes))
                if hid in overrides
                else row
                for hid, row in zip(ids, rows, strict=True)
            ]
            os_tests[os_name][t.id] = make(os_rows, os_name)

    model = Model(hypotheses=tuple(ids), tests=test_models)
    os_models = {os_name: Model(hypotheses=tuple(ids), tests=os_tests[os_name]) for os_name in OS_FAMILIES}
    return KnowledgeBase(
        hypotheses=hyps,
        tests=tests,
        priors=priors,
        model=model,
        os_models=os_models,
        floor=floor,
        source=source,
    )


def load_knowledge(directory: Path | None = None, floor: float = DEFAULT_FLOOR) -> KnowledgeBase:
    """Load the knowledge base from `directory` (default: the bundled knowledge/ folder)."""
    if directory is None:
        return _load_default(floor)
    return _load(directory, floor)


@lru_cache(maxsize=4)
def _load_default(floor: float) -> KnowledgeBase:
    return _load(knowledge_dir(), floor)


def _load(directory: Path, floor: float) -> KnowledgeBase:
    return build_knowledge(
        _parse(directory / "hypotheses.yaml", HypothesesFile),
        _parse(directory / "tests.yaml", TestsFile),
        _parse(directory / "priors.yaml", PriorsFile),
        floor=floor,
        source=directory,
    )

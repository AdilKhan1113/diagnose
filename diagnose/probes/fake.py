"""A probe backend that replays outcomes from a scenario instead of touching the network.

Used by the demo mode, the simulator and the tests. A scenario names the true cause and, for any test it
wants to pin, the outcome, raw values and duration to report. Tests the scenario doesn't mention get the
most likely outcome for the true cause (deterministic), or a sample from its likelihood row when a seed
is given.
"""

from __future__ import annotations

import random
import time
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from diagnose.knowledge.loader import KnowledgeBase
from diagnose.knowledge.models import OsFamily
from diagnose.paths import scenarios_dir
from diagnose.probes.base import ProbeContext, ProbeResult


class ScriptedResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: str
    summary: str = ""
    raw: dict[str, Any] = Field(default_factory=dict)
    duration: float | None = None
    error: str | None = None


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    title: str
    story: str = ""
    truth: str
    os: OsFamily = "windows"
    target: str | None = None
    # Some demos show Diagnose stopping honestly short of certainty, because the tests can't separate the causes.
    expect_confident: bool = True
    platform: dict[str, Any] = Field(default_factory=dict)
    results: dict[str, ScriptedResult] = Field(default_factory=dict)


def load_scenario(path_or_id: str | Path) -> Scenario:
    path = Path(path_or_id)
    if not path.suffix:
        path = scenarios_dir() / f"{path_or_id}.yaml"
    with path.open(encoding="utf-8") as fh:
        return Scenario.model_validate(yaml.safe_load(fh))


def list_scenarios() -> list[Scenario]:
    return sorted((load_scenario(p) for p in scenarios_dir().glob("*.yaml")), key=lambda s: s.title)


class FakeProber:
    """Replays a scenario. `pace` > 0 sleeps that fraction of each duration, kept between `min_sleep` and
    `max_sleep` seconds, so a live demo can be followed step by step."""

    def __init__(
        self,
        scenario: Scenario,
        kb: KnowledgeBase,
        seed: int | None = None,
        pace: float = 0.0,
        max_sleep: float = 1.2,
        min_sleep: float = 0.6,
    ) -> None:
        if scenario.truth not in kb.hypothesis_ids:
            raise ValueError(f"scenario {scenario.id!r}: unknown truth {scenario.truth!r}")
        for tid, res in scenario.results.items():
            if res.outcome not in kb.test(tid).outcomes:
                raise ValueError(f"scenario {scenario.id!r}: {tid} has no outcome {res.outcome!r}")
        self.scenario = scenario
        self.kb = kb
        self.os_family: OsFamily = scenario.os
        self._rng = random.Random(seed) if seed is not None else None
        self._pace = pace
        self._max_sleep = max_sleep
        self._min_sleep = min_sleep

    def _default_outcome(self, test_id: str) -> str:
        model = self.kb.model_for(self.scenario.os)
        test = model.tests[test_id]
        row = test.likelihood[model.index(self.scenario.truth)]
        if self._rng is None:
            return test.outcomes[max(range(len(row)), key=lambda i: (row[i], -i))]
        return self._rng.choices(test.outcomes, weights=row, k=1)[0]

    def run(self, test_id: str, ctx: ProbeContext) -> ProbeResult:
        test = self.kb.test(test_id)
        scripted = self.scenario.results.get(test_id)
        if scripted is not None:
            outcome, summary, raw, error = (
                scripted.outcome,
                scripted.summary,
                dict(scripted.raw),
                scripted.error,
            )
            duration = scripted.duration if scripted.duration is not None else test.cost
        else:
            outcome, summary, raw, error = self._default_outcome(test_id), "", {}, None
            duration = test.cost
        if self._pace > 0:  # demo pacing: slow enough to follow each step, never as slow as real timeouts
            time.sleep(min(max(duration * self._pace, self._min_sleep), self._max_sleep))
        return ProbeResult(
            test_id=test_id,
            outcome=outcome,
            duration=duration,
            raw=raw,
            summary=summary or f"{test.name}: {outcome}",
            error=error,
        )

    def platform_info(self) -> dict[str, Any]:
        info: dict[str, Any] = {"os_family": self.scenario.os, "backend": "demo"}
        info.update(self.scenario.platform)
        return info

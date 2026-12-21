"""The contract every probe backend (Windows, Linux, macOS, fake) implements."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from diagnose.config import Endpoints
from diagnose.knowledge.models import OsFamily

INCONCLUSIVE = "inconclusive"


class ProbeResult(BaseModel):
    """The outcome of one test, plus the raw values behind it (shown in reports)."""

    model_config = ConfigDict(frozen=True)

    test_id: str
    outcome: str
    duration: float = Field(ge=0.0)
    raw: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""
    error: str | None = None


class ProbeContext(BaseModel):
    """What a probe needs to know about this run."""

    model_config = ConfigDict(frozen=True)

    endpoints: Endpoints
    target: str | None = None
    allow_slow: bool = False
    timeout_s: float = 5.0


@runtime_checkable
class Prober(Protocol):
    """Runs one test and reports what it saw. Must never change system settings."""

    os_family: OsFamily

    def run(self, test_id: str, ctx: ProbeContext) -> ProbeResult: ...

    def platform_info(self) -> dict[str, Any]: ...


ProbeFn = Callable[[ProbeContext], tuple[str, dict[str, Any], str]]
"""A probe implementation returns (outcome, raw data, one-line summary)."""


def timed(test_id: str, fn: ProbeFn, ctx: ProbeContext) -> ProbeResult:
    """Run a probe function, timing it and turning any exception into an `inconclusive` result.

    A missing tool, an unexpected output format or a permission error must never crash a diagnosis:
    the engine simply learns less from that test.
    """
    start = time.perf_counter()
    try:
        outcome, raw, summary = fn(ctx)
        error = None
    except Exception as exc:  # deliberately broad: see docstring
        outcome, raw, summary = INCONCLUSIVE, {}, "test could not be completed"
        error = f"{type(exc).__name__}: {exc}"
    return ProbeResult(
        test_id=test_id,
        outcome=outcome,
        duration=time.perf_counter() - start,
        raw=raw,
        summary=summary,
        error=error,
    )

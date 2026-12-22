"""Pydantic models for the knowledge-base YAML files. Validation errors name the file and the field."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

OsFamily = Literal["windows", "macos", "linux"]
OS_FAMILIES: tuple[OsFamily, ...] = ("windows", "macos", "linux")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FixSteps(_Strict):
    windows: list[str] = Field(min_length=1)
    macos: list[str] = Field(min_length=1)
    linux: list[str] = Field(min_length=1)

    def for_os(self, os_family: OsFamily) -> list[str]:
        return list(getattr(self, os_family))


class Hypothesis(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str
    headline: str
    explanation: str
    confirm: str
    fixes: FixSteps
    technical: dict[OsFamily, list[str]] = Field(default_factory=dict)
    owner_note: str | None = None
    next_steps: list[str] = Field(default_factory=list)
    requires: list[str] = Field(default_factory=list)

    def technical_for(self, os_family: OsFamily) -> list[str]:
        return list(self.technical.get(os_family, []))


class HypothesesFile(_Strict):
    hypotheses: list[Hypothesis] = Field(min_length=1)


class DiagnosticTest(_Strict):
    """One test as written in tests.yaml (raw, before the probability floor is applied)."""

    __test__ = False

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str
    description: str
    cost: float = Field(gt=0)
    # Where a test takes much longer on one system, e.g. reading the Wi-Fi signal on macOS.
    os_cost: dict[OsFamily, Annotated[float, Field(gt=0)]] = Field(default_factory=dict)
    outcomes: list[str] = Field(min_length=2)
    requires: list[str] = Field(default_factory=list)
    opt_in: bool = False
    likelihoods: dict[str, dict[str, float]]
    # Rows that differ by operating system, e.g. what a DHCP failure looks like on Linux (no address) versus
    # Windows (a self-assigned 169.254.x.x address). Only the rows listed are replaced.
    os_likelihoods: dict[OsFamily, dict[str, dict[str, float]]] = Field(default_factory=dict)

    @field_validator("outcomes")
    @classmethod
    def _outcomes_valid(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("outcomes must be unique")
        if "inconclusive" not in v:
            raise ValueError("every test must have an 'inconclusive' outcome")
        return v


class TestsFile(_Strict):
    __test__ = False

    tests: list[DiagnosticTest] = Field(min_length=1)


class PriorsFile(_Strict):
    priors: dict[str, float]

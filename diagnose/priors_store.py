"""Learned priors: let this machine's own confirmed history shift the starting probabilities.

The default priors describe a typical home or small-office network. A user's own network has its own habits:
a flaky router, a VPN that breaks every Monday. When the user confirms what the real cause was, Diagnose
adds one count for it, and future runs start from a Dirichlet posterior:

    P(h) = (α · π₀(h) + n_h) / (α + N)

π₀ are the default priors, n_h the confirmed counts, N their total, and α the weight of the defaults
(α = 20: the defaults act like 20 earlier diagnoses). After 5 confirmed router freezes, `gateway_down`
starts at (20·0.09 + 5) / 25 ≈ 27% instead of 9%. The defaults never disappear, so a rare cause is never
ruled out by history alone.

Only verdicts the user confirmed are counted, never Diagnose's own guesses: learning from its own output
would make it more confident in its mistakes. The counts are stored in a local JSON file and never leave
the machine.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from diagnose.paths import user_data_dir

ALPHA = 20.0
FILE_NAME = "learned_priors.json"


def default_path() -> Path:
    return user_data_dir() / FILE_NAME


class PriorStore:
    def __init__(self, path: Path | None = None, alpha: float = ALPHA) -> None:
        if alpha <= 0:
            raise ValueError("alpha must be positive")
        self.path = path or default_path()
        self.alpha = alpha
        self.counts: dict[str, int] = {}
        self.history: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError):
            return  # a damaged file is ignored rather than breaking diagnosis
        if not isinstance(data, dict):
            return
        raw_counts = data.get("counts", {})
        if isinstance(raw_counts, dict):
            self.counts = {str(k): int(v) for k, v in raw_counts.items() if isinstance(v, int) and v > 0}
        raw_history = data.get("history", [])
        if isinstance(raw_history, list):
            self.history = [h for h in raw_history if isinstance(h, dict)][-200:]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"version": 1, "counts": self.counts, "history": self.history[-200:]}, indent=2),
            encoding="utf-8",
        )
        tmp.replace(self.path)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def confirm(self, hypothesis: str, known: Mapping[str, float]) -> None:
        """Record that `hypothesis` was the real cause (as confirmed by the user)."""
        if hypothesis not in known:
            raise ValueError(f"unknown cause {hypothesis!r}")
        self.counts[hypothesis] = self.counts.get(hypothesis, 0) + 1
        self.history.append({"cause": hypothesis, "at": datetime.now(UTC).isoformat(timespec="seconds")})
        self.save()

    def reset(self) -> None:
        self.counts = {}
        self.history = []
        if self.path.exists():
            self.path.unlink()

    def priors(self, defaults: Mapping[str, float]) -> dict[str, float]:
        """Dirichlet posterior mean over the default hypotheses (unknown ids in the file are ignored)."""
        z0 = math.fsum(defaults.values())
        counts = {h: self.counts.get(h, 0) for h in defaults}
        n = sum(counts.values())
        return {h: (self.alpha * defaults[h] / z0 + counts[h]) / (self.alpha + n) for h in defaults}

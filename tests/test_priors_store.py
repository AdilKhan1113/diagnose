"""Learned priors: Dirichlet counts from confirmed diagnoses, stored locally."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from diagnose.priors_store import PriorStore


def test_no_history_means_default_priors(kb, tmp_path: Path):
    store = PriorStore(tmp_path / "p.json")
    pri = store.priors(kb.priors)
    assert pri == pytest.approx(dict(kb.priors))
    assert store.total == 0


def test_confirmations_shift_priors_by_the_dirichlet_formula(kb, tmp_path: Path):
    path = tmp_path / "p.json"
    store = PriorStore(path, alpha=20)
    for _ in range(5):
        store.confirm("gateway_down", kb.priors)
    pri = store.priors(kb.priors)
    # (20 · 0.09 + 5) / (20 + 5) = 0.272
    assert pri["gateway_down"] == pytest.approx((20 * kb.priors["gateway_down"] + 5) / 25)
    assert pri["upstream_down"] == pytest.approx(20 * kb.priors["upstream_down"] / 25)
    assert math.fsum(pri.values()) == pytest.approx(1.0)
    assert min(pri.values()) > 0  # history never rules a cause out
    # Persisted and reloaded.
    again = PriorStore(path, alpha=20)
    assert again.counts == {"gateway_down": 5} and len(again.history) == 5
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 1


def test_unknown_cause_rejected_and_reset(kb, tmp_path: Path):
    store = PriorStore(tmp_path / "p.json")
    with pytest.raises(ValueError):
        store.confirm("moon_phase", kb.priors)
    store.confirm("dns_failure", kb.priors)
    store.reset()
    assert store.total == 0 and not (tmp_path / "p.json").exists()
    with pytest.raises(ValueError):
        PriorStore(tmp_path / "x.json", alpha=0)


def test_damaged_or_foreign_files_are_ignored(kb, tmp_path: Path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert PriorStore(bad).total == 0
    odd = tmp_path / "odd.json"
    odd.write_text(
        json.dumps({"counts": {"gateway_down": 2, "old_cause": 9, "neg": -3, "str": "x"}}), encoding="utf-8"
    )
    store = PriorStore(odd)
    assert store.counts == {"gateway_down": 2, "old_cause": 9}
    pri = store.priors(kb.priors)
    assert "old_cause" not in pri and math.fsum(pri.values()) == pytest.approx(1.0)
    listy = tmp_path / "list.json"
    listy.write_text("[1, 2]", encoding="utf-8")
    assert PriorStore(listy).total == 0

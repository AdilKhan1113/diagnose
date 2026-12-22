"""One diagnosis run: choose a test, run it, update the belief, repeat, then explain the result.

`Session.events()` yields typed events (started → chose/observed pairs → finished). The CLI's live view,
the web API's event stream and the simulator all consume the same events, so they can't drift apart.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from diagnose.config import Endpoints, load_endpoints
from diagnose.engine.belief import Belief
from diagnose.engine.policy import Choice, PolicyConfig, StopReason, choose_next
from diagnose.knowledge.loader import KnowledgeBase
from diagnose.knowledge.models import OsFamily
from diagnose.probes.base import INCONCLUSIVE, ProbeContext, Prober, ProbeResult
from diagnose.probes.netguard import normalise_target

RULED_OUT_BELOW = 0.01
NO_FAULT = "no_fault"


# ---- event and result models ----------------------------------------------------------------------
class BeliefItem(BaseModel):
    id: str
    name: str
    p: float


class CandidateView(BaseModel):
    test_id: str
    name: str
    ig: float
    cost: float
    score: float


class Shift(BaseModel):
    hypothesis: str
    name: str
    before: float
    after: float
    kind: Literal["raised", "lowered", "ruled_out"]

    def describe(self) -> str:
        verb = {"raised": "raised", "lowered": "lowered", "ruled_out": "ruled out"}[self.kind]
        return f"{verb} “{self.name}” ({self.before:.0%} → {self.after:.0%})"


class Step(BaseModel):
    index: int
    test_id: str
    test_name: str
    reason: str
    ig: float
    score: float
    cost: float
    separates: list[str] | None = None
    ranking: list[CandidateView] = Field(default_factory=list)
    outcome: str
    duration: float
    summary: str
    raw: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    shift: Shift | None = None
    belief_after: list[BeliefItem] = Field(default_factory=list)


class EvidenceItem(BaseModel):
    test_id: str
    test_name: str
    outcome: str
    summary: str
    ratio: float  # how many times more likely this result is under the verdict than under the rest
    supports: bool


class Verdict(BaseModel):
    hypothesis: str
    name: str
    headline: str
    explanation: str
    confidence: float
    confident: bool
    stop_reason: StopReason
    message: str
    top: list[BeliefItem]
    evidence: list[EvidenceItem]
    fixes: list[str]
    technical: list[str]
    owner_note: str | None
    next_steps: list[str]
    human_checks: list[str]


class SessionResult(BaseModel):
    started_at: datetime
    os_family: OsFamily
    target: str | None
    allow_slow: bool
    config: dict[str, float]
    elapsed_s: float
    steps: list[Step]
    belief: list[BeliefItem]
    verdict: Verdict
    platform: dict[str, Any] = Field(default_factory=dict)


class StartedEvent(BaseModel):
    type: Literal["started"] = "started"
    hypotheses: list[BeliefItem]
    target: str | None
    os_family: OsFamily
    tests_available: list[str]


class ChoseEvent(BaseModel):
    type: Literal["chose"] = "chose"
    index: int
    test_id: str
    test_name: str
    reason: str
    ig: float
    score: float
    cost: float
    separates: list[str] | None
    ranking: list[CandidateView]


class ObservedEvent(BaseModel):
    type: Literal["observed"] = "observed"
    step: Step
    belief: list[BeliefItem]
    elapsed_s: float


class FinishedEvent(BaseModel):
    type: Literal["finished"] = "finished"
    result: SessionResult


Event = StartedEvent | ChoseEvent | ObservedEvent | FinishedEvent


# ---- the session ----------------------------------------------------------------------------------
class Session:
    def __init__(
        self,
        kb: KnowledgeBase,
        prober: Prober,
        target: str | None = None,
        config: PolicyConfig | None = None,
        endpoints: Endpoints | None = None,
        priors: dict[str, float] | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.kb = kb
        self.prober = prober
        self.target = target.strip() if target and target.strip() else None
        if self.target:
            normalise_target(self.target)  # raises ValueError for anything that isn't a website address
        self.config = config or PolicyConfig()
        self.facts: frozenset[str] = frozenset({"target_site"} if self.target else ())
        self.model = kb.session_model(self.facts, prober.os_family)
        self.prior = kb.session_priors(self.facts, priors)
        self.ctx = ProbeContext(
            endpoints=endpoints or load_endpoints(),
            target=self.target,
            allow_slow=self.config.allow_opt_in,
            timeout_s=timeout_s,
        )
        self.result: SessionResult | None = None

    # ---- helpers ----------------------------------------------------------------------------
    def _name(self, hypothesis_id: str) -> str:
        return self.kb.hypothesis(hypothesis_id).name

    def _belief_items(self, belief: Belief) -> list[BeliefItem]:
        return [BeliefItem(id=h, name=self._name(h), p=p) for h, p in belief.ranked()]

    def _reason(self, choice: Choice) -> str:
        name = self.kb.test(choice.test_id).name
        if choice.separates:
            a, b = (self._name(h) for h in choice.separates)
            return f"Checking {name} next: it best separates “{a}” from “{b}”."
        return f"Checking {name} next: it is the most informative test per second."

    def _shift(self, before: Belief, after: Belief) -> Shift | None:
        pb, pa = before.as_dict(), after.as_dict()
        h = max(pb, key=lambda k: (abs(pa[k] - pb[k]), k))
        if abs(pa[h] - pb[h]) < 1e-6:
            return None
        if pa[h] > pb[h]:
            kind: Literal["raised", "lowered", "ruled_out"] = "raised"
        else:
            kind = "ruled_out" if pa[h] < RULED_OUT_BELOW else "lowered"
        return Shift(hypothesis=h, name=self._name(h), before=pb[h], after=pa[h], kind=kind)

    def _run_probe(self, test_id: str) -> ProbeResult:
        test = self.kb.test(test_id)
        try:
            res = self.prober.run(test_id, self.ctx)
        except Exception as exc:  # a broken probe must not end the diagnosis
            return ProbeResult(
                test_id=test_id,
                outcome=INCONCLUSIVE,
                duration=0.0,
                summary="test could not be completed",
                error=f"{type(exc).__name__}: {exc}",
            )
        if res.outcome not in test.outcomes:
            return res.model_copy(
                update={
                    "outcome": INCONCLUSIVE,
                    "error": f"probe returned unknown outcome {res.outcome!r}",
                }
            )
        return res

    # ---- main loop --------------------------------------------------------------------------
    def events(self) -> Iterator[Event]:
        started_at = datetime.now(UTC)
        belief = Belief.from_mapping(self.model.hypotheses, self.prior)
        done: list[str] = []
        steps: list[Step] = []
        elapsed = 0.0

        yield StartedEvent(
            hypotheses=self._belief_items(belief),
            target=self.target,
            os_family=self.prober.os_family,
            tests_available=[
                t
                for t, m in self.model.tests.items()
                if m.requires.issubset(self.facts) and (self.config.allow_opt_in or not m.opt_in)
            ],
        )

        while True:
            choice, reason = choose_next(self.model, belief, done, self.facts, self.config, elapsed)
            if choice is None:
                assert reason is not None
                break
            test = self.kb.test(choice.test_id)
            ranking = [
                CandidateView(
                    test_id=c.test_id,
                    name=self.kb.test(c.test_id).name,
                    ig=c.ig,
                    cost=c.cost,
                    score=c.score,
                )
                for c in choice.ranking[:6]
            ]
            why = self._reason(choice)
            yield ChoseEvent(
                index=len(steps) + 1,
                test_id=choice.test_id,
                test_name=test.name,
                reason=why,
                ig=choice.ig,
                score=choice.score,
                cost=choice.cost,
                separates=list(choice.separates) if choice.separates else None,
                ranking=ranking,
            )

            res = self._run_probe(choice.test_id)
            after = belief.update(self.model.tests[choice.test_id].column(res.outcome))
            elapsed += res.duration
            step = Step(
                index=len(steps) + 1,
                test_id=choice.test_id,
                test_name=test.name,
                reason=why,
                ig=choice.ig,
                score=choice.score,
                cost=choice.cost,
                separates=list(choice.separates) if choice.separates else None,
                ranking=ranking,
                outcome=res.outcome,
                duration=res.duration,
                summary=res.summary,
                raw=res.raw,
                error=res.error,
                shift=self._shift(belief, after),
                belief_after=self._belief_items(after),
            )
            steps.append(step)
            done.append(choice.test_id)
            belief = after
            yield ObservedEvent(step=step, belief=step.belief_after, elapsed_s=elapsed)

        self.result = SessionResult(
            started_at=started_at,
            os_family=self.prober.os_family,
            target=self.target,
            allow_slow=self.config.allow_opt_in,
            config={
                "threshold": self.config.threshold,
                "min_ig": self.config.min_ig,
                "budget_s": self.config.budget_s,
                "lambda": self.config.lam,
            },
            elapsed_s=elapsed,
            steps=steps,
            belief=self._belief_items(belief),
            verdict=self._verdict(belief, steps, reason),
            platform=self.prober.platform_info(),
        )
        yield FinishedEvent(result=self.result)

    def run(self) -> SessionResult:
        for _ in self.events():
            pass
        assert self.result is not None
        return self.result

    # ---- the verdict ------------------------------------------------------------------------
    def _evidence(self, top: str, steps: list[Step], confident: bool) -> list[EvidenceItem]:
        """Rank observations by how strongly they favour `top` over the alternatives.

        For each observation o: ratio = P(o | top) / P(o | not top), where P(o | not top) averages the
        other hypotheses weighted by their prior. A ratio above 1 supports the verdict.
        """
        idx = {h: i for i, h in enumerate(self.model.hypotheses)}
        others = [h for h in self.model.hypotheses if h != top]
        z_other = math.fsum(self.prior[h] for h in others)
        items = []
        for s in steps:
            col = self.model.tests[s.test_id].column(s.outcome)
            p_top = col[idx[top]]
            p_rest = (
                math.fsum(self.prior[h] * col[idx[h]] for h in others) / z_other
                if others and z_other > 0
                else p_top
            )
            ratio = p_top / p_rest if p_rest > 0 else math.inf
            items.append(
                EvidenceItem(
                    test_id=s.test_id,
                    test_name=s.test_name,
                    outcome=s.outcome,
                    summary=s.summary,
                    ratio=ratio,
                    supports=ratio > 1.0,
                )
            )
        supporting = sorted((e for e in items if e.supports), key=lambda e: -e.ratio)[:4]
        if len(supporting) < 2:
            rest = sorted(
                (e for e in items if not e.supports),
                key=lambda e: -abs(math.log(e.ratio)) if e.ratio > 0 else 0.0,
            )
            supporting += rest[: 2 - len(supporting)]
        if not confident:
            # An unsure verdict has to show what is holding it back, not only what speaks for it.
            against = min((e for e in items if not e.supports), key=lambda e: e.ratio, default=None)
            if against is not None and against not in supporting:
                supporting = [*supporting[:3], against]
        return supporting

    def _verdict(self, belief: Belief, steps: list[Step], reason: StopReason | None) -> Verdict:
        assert reason is not None
        ranked = belief.ranked()
        top_id, top_p = ranked[0]
        h = self.kb.hypothesis(top_id)
        confident = top_p >= self.config.threshold
        top3 = [BeliefItem(id=i, name=self._name(i), p=p) for i, p in ranked[:3]]
        os_family = self.prober.os_family

        if confident:
            message = f"{h.headline} (confidence {top_p:.0%} after {len(steps)} tests.)"
            human_checks: list[str] = []
        else:
            why = {
                StopReason.NO_INFORMATIVE_TEST: "no remaining test would tell these causes apart",
                StopReason.BUDGET: "the time budget ran out",
                StopReason.CONFIDENT: "",
            }[reason]
            others = [f"{b.name} ({b.p:.0%})" for b in top3[1:]]
            if top_id == NO_FAULT:
                message = (
                    f"Your connection looks healthy right now ({top_p:.0%} sure), but Diagnose can't rule out "
                    f"{' or '.join(others)}: {why}. If something still feels wrong, check these by hand."
                )
            else:
                message = (
                    f"Diagnose couldn't be sure: {why}. The most likely cause is {h.name} at {top_p:.0%}, "
                    f"but {' and '.join(others)} are also possible. Check these by hand before acting."
                )
            human_checks = [f"{b.name}: {self.kb.hypothesis(b.id).confirm}" for b in top3]
            skipped_slow = [
                t
                for t, m in self.model.tests.items()
                if m.opt_in and not self.config.allow_opt_in and t not in {s.test_id for s in steps}
            ]
            if skipped_slow:
                names = ", ".join(self.kb.test(t).name for t in skipped_slow)
                human_checks.append(f"Run again with --allow-slow to include: {names}.")

        return Verdict(
            hypothesis=top_id,
            name=h.name,
            headline=h.headline,
            explanation=" ".join(h.explanation.split()),
            confidence=top_p,
            confident=confident,
            stop_reason=reason,
            message=message,
            top=top3,
            evidence=self._evidence(top_id, steps, confident),
            fixes=h.fixes.for_os(os_family),
            technical=h.technical_for(os_family),
            owner_note=h.owner_note,
            next_steps=list(h.next_steps),
            human_checks=human_checks,
        )

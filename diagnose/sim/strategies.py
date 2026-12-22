"""Three ways to diagnose the same case.

1. Diagnose: the real Session (information gain per second), fed by the fake probe backend.
2. Fixed checklist: run every test in a sensible technician's order, then pick the most likely cause.
3. Fixed decision tree: the if/else flowchart found in helpdesk guides. It reads one result at a time
   and jumps to a conclusion; it never weighs evidence.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from diagnose.config import Endpoints, load_endpoints
from diagnose.engine.belief import Belief
from diagnose.engine.policy import PolicyConfig
from diagnose.engine.session import Session
from diagnose.knowledge.loader import KnowledgeBase
from diagnose.probes.fake import FakeProber, Scenario, ScriptedResult
from diagnose.sim.cases import Case

# A technician's order: physical layer up, then addressing, routing, DNS, the web, then quality.
CHECKLIST_ORDER = (
    "link_status",
    "wifi_signal",
    "ip_config",
    "subnet_sanity",
    "ping_gateway",
    "ping_public_ip",
    "dns_system",
    "dns_direct",
    "captive_check",
    "https_check",
    "clock_check",
    "proxy_check",
    "loss_latency",
    "traceroute_locate",
    "target_site",
)


@dataclass(frozen=True)
class StrategyResult:
    ranked: tuple[str, ...]  # best guess first; at least one entry
    tests: tuple[str, ...]  # tests consulted, in order
    seconds: float
    confidence: float | None = None  # posterior of the top guess, for probabilistic strategies
    confident: bool | None = None  # whether the strategy itself claimed to be sure (Diagnose only)


Strategy = Callable[[KnowledgeBase, Case], StrategyResult]


def _seconds(kb: KnowledgeBase, case: Case, tests: tuple[str, ...]) -> float:
    model = kb.model_for(case.os)
    return sum(model.tests[t].cost for t in tests)


# ---- 1. Diagnose ------------------------------------------------------------------------------------
def make_diagnose(config: PolicyConfig | None = None, endpoints: Endpoints | None = None) -> Strategy:
    cfg = config or PolicyConfig()
    eps = endpoints or load_endpoints()

    def diagnose(kb: KnowledgeBase, case: Case) -> StrategyResult:
        scenario = Scenario(
            id=f"case-{case.index}",
            title="simulated case",
            truth=case.truth,
            os=case.os,
            target=case.target,
            results={t: ScriptedResult(outcome=o) for t, o in case.outcomes.items()},
        )
        result = Session(kb, FakeProber(scenario, kb), target=case.target, config=cfg, endpoints=eps).run()
        tests = tuple(s.test_id for s in result.steps)
        return StrategyResult(
            ranked=tuple(b.id for b in result.belief),
            tests=tests,
            seconds=_seconds(kb, case, tests),
            confidence=result.verdict.confidence,
            confident=result.verdict.confident,
        )

    return diagnose


# ---- 2. Fixed checklist -------------------------------------------------------------------------------
def make_checklist(allow_slow: bool = False) -> Strategy:
    def checklist(kb: KnowledgeBase, case: Case) -> StrategyResult:
        model = kb.session_model(case.facts, case.os)
        prior = kb.session_priors(case.facts)
        belief = Belief.from_mapping(model.hypotheses, prior)
        used = []
        for tid in CHECKLIST_ORDER:
            test = model.tests[tid]
            if tid not in case.outcomes or (test.opt_in and not allow_slow):
                continue
            belief = belief.update(test.column(case.outcomes[tid]))
            used.append(tid)
        ranked = belief.ranked()
        tests = tuple(used)
        return StrategyResult(
            ranked=tuple(h for h, _ in ranked),
            tests=tests,
            seconds=_seconds(kb, case, tests),
            confidence=ranked[0][1],
        )

    return checklist


# ---- 3. Fixed decision tree -----------------------------------------------------------------------------
class _Reader:
    """Reads outcomes for the tree and remembers which tests it looked at."""

    def __init__(self, case: Case) -> None:
        self.case = case
        self.used: list[str] = []

    def __call__(self, test_id: str) -> str:
        if test_id not in self.used:
            self.used.append(test_id)
        return self.case.outcomes.get(test_id, "inconclusive")


def _tree(r: _Reader, has_target: bool) -> list[str]:
    """A typical helpdesk flowchart. 'inconclusive' is treated as a pass, as a flowchart would."""
    if r("link_status") == "down":
        if r("wifi_signal") == "disconnected":
            return ["wifi_disconnected", "adapter_down"]
        return ["adapter_down", "wifi_disconnected"]

    ip = r("ip_config")
    if ip in ("apipa", "none"):
        return ["dhcp_failure", "adapter_down", "wifi_disconnected"]
    if ip == "static_suspect":
        return ["bad_static_config", "dhcp_failure"]

    if r("ping_gateway") == "fail":
        if r("subnet_sanity") == "mismatch":
            return ["bad_static_config", "gateway_down"]
        if r("wifi_signal") == "weak":
            return ["wifi_weak", "gateway_down"]
        return ["gateway_down", "bad_static_config", "wifi_weak"]

    if r("ping_public_ip") == "fail":
        if r("captive_check") == "redirected":
            return ["captive_portal", "upstream_down"]
        return ["upstream_down", "captive_portal", "proxy_or_vpn"]

    dns = r("dns_system")
    if dns == "fail":
        if r("dns_direct") == "ok":
            return ["dns_misconfigured", "dns_failure"]
        return ["dns_failure", "dns_misconfigured"]

    captive = r("captive_check")
    if captive == "redirected":
        return ["captive_portal"]
    if captive == "fail":
        if r("proxy_check") in ("proxy_set", "vpn_active"):
            return ["proxy_or_vpn"]
        return ["proxy_or_vpn", "congestion", "wifi_weak"]

    https = r("https_check")
    if https == "tls_error":
        if r("clock_check") == "skewed":
            return ["clock_skew", "captive_portal"]
        return ["captive_portal", "proxy_or_vpn", "clock_skew"]
    if https == "fail":
        return ["proxy_or_vpn", "congestion", "wifi_weak"]

    if dns == "slow" or r("loss_latency") in ("degraded", "bad"):
        if r("wifi_signal") == "weak":
            return ["wifi_weak", "congestion"]
        return ["congestion", "wifi_weak"]

    if has_target and r("target_site") == "fail":
        return ["site_down", "no_fault"]
    return ["no_fault", "wifi_weak", "congestion"]


def decision_tree(kb: KnowledgeBase, case: Case) -> StrategyResult:
    reader = _Reader(case)
    ranked = _tree(reader, case.target is not None)
    applicable = set(kb.applicable_hypotheses(case.facts))
    ranked = [h for h in ranked if h in applicable]
    tests = tuple(reader.used)
    return StrategyResult(ranked=tuple(ranked), tests=tests, seconds=_seconds(kb, case, tests))

"""`diagnose simulate`: generate cases, run every strategy, print and record the comparison."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from diagnose.engine.policy import PolicyConfig
from diagnose.knowledge.loader import KnowledgeBase
from diagnose.resultsdoc import replace_section
from diagnose.sim.cases import generate_cases
from diagnose.sim.evaluate import Metrics, evaluate
from diagnose.sim.report import RunInfo, results_section, svg_chart
from diagnose.sim.strategies import Strategy, decision_tree, make_checklist, make_diagnose

DIAGNOSE = "Diagnose"
NOISE_LEVELS = (0.0, 0.1, 0.2)


def strategies(config: PolicyConfig | None = None) -> dict[str, Strategy]:
    cfg = config or PolicyConfig()
    return {
        DIAGNOSE: make_diagnose(cfg),
        "Diagnose, λ = 0": make_diagnose(
            PolicyConfig(
                threshold=cfg.threshold,
                min_ig=cfg.min_ig,
                budget_s=cfg.budget_s,
                lam=0.0,
                allow_opt_in=cfg.allow_opt_in,
            )
        ),
        "Fixed checklist": make_checklist(cfg.allow_opt_in),
        "Decision tree": decision_tree,
    }


@dataclass
class SimulationOutput:
    info: RunInfo
    metrics: dict[str, Metrics]
    noise_sweep: dict[float, dict[str, Metrics]] | None


def simulate(
    kb: KnowledgeBase,
    cases: int,
    seed: int,
    p_target: float = 0.3,
    noise: float = 0.0,
    config: PolicyConfig | None = None,
    sweep_cases: int = 0,
    command: str = "",
) -> SimulationOutput:
    strats = strategies(config)
    metrics = evaluate(kb, generate_cases(kb, cases, seed, p_target, noise), strats)
    sweep = None
    if sweep_cases > 0:
        main_only = {k: strats[k] for k in (DIAGNOSE, "Fixed checklist", "Decision tree")}
        sweep = {
            lvl: evaluate(kb, generate_cases(kb, sweep_cases, seed + 1, p_target, lvl), main_only)
            for lvl in NOISE_LEVELS
        }
    info = RunInfo(
        cases=cases,
        seed=seed,
        p_target=p_target,
        noise=noise,
        command=command or f"diagnose simulate --cases {cases} --seed {seed}",
    )
    return SimulationOutput(info, metrics, sweep)


def write_results(kb: KnowledgeBase, out: SimulationOutput, results_md: Path) -> Path:
    chart = results_md.parent / "img" / "simulator.svg"
    chart.parent.mkdir(parents=True, exist_ok=True)
    title = f"Simulator: {out.info.cases:,} cases, seed {out.info.seed}"
    chart.write_text(svg_chart(out.metrics, DIAGNOSE, title) + "\n", encoding="utf-8")
    section = results_section(
        kb,
        out.info,
        out.metrics,
        DIAGNOSE,
        chart_path=str(chart.relative_to(results_md.parent)),
        noise_sweep=out.noise_sweep,
    )
    replace_section(results_md, "simulator", section)
    return chart

"""Command-line interface: `diagnose run`, `diagnose simulate`, `diagnose report`, `diagnose serve`."""

from __future__ import annotations

import shlex
import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from diagnose import __version__
from diagnose.engine.policy import PolicyConfig
from diagnose.knowledge import load_knowledge

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Find out why the internet isn't working: one well-chosen test at a time.",
)
console = Console()


@app.command()
def version() -> None:
    """Print the version."""
    console.print(f"diagnose {__version__}")


@app.command()
def simulate(
    cases: Annotated[int, typer.Option(min=1, help="Number of synthetic cases.")] = 10_000,
    seed: Annotated[int, typer.Option(help="Random seed: same seed, same numbers.")] = 42,
    p_target: Annotated[
        float, typer.Option(min=0.0, max=1.0, help="Share of cases with a named site.")
    ] = 0.3,
    noise: Annotated[float, typer.Option(min=0.0, max=1.0, help="Chance each outcome is randomised.")] = 0.0,
    sweep: Annotated[
        int, typer.Option(min=0, help="Cases per noise level for the robustness table (0 = skip).")
    ] = 2_000,
    lam: Annotated[float, typer.Option("--lambda", min=0.0, help="Cost exponent λ.")] = 1.0,
    threshold: Annotated[float, typer.Option(min=0.01, max=1.0)] = 0.90,
    out: Annotated[Path, typer.Option(help="RESULTS.md to update.")] = Path("docs/RESULTS.md"),
    write: Annotated[bool, typer.Option(help="Write the RESULTS.md section and chart.")] = True,
) -> None:
    """Compare Diagnose with a fixed checklist and a decision tree on synthetic cases."""
    from diagnose.sim.report import SUMMARY_HEADER, summary_rows
    from diagnose.sim.run import simulate as run_simulation
    from diagnose.sim.run import write_results

    kb = load_knowledge()
    command = "diagnose simulate " + shlex.join(sys.argv[2:]) if len(sys.argv) > 2 else ""
    with console.status(f"Simulating {cases:,} cases…"):
        result = run_simulation(
            kb,
            cases,
            seed,
            p_target=p_target,
            noise=noise,
            config=PolicyConfig(lam=lam, threshold=threshold),
            sweep_cases=sweep,
            command=command.strip() or f"diagnose simulate --cases {cases} --seed {seed}",
        )
    table = Table(title=f"{cases:,} cases, seed {seed}")
    for i, h in enumerate(SUMMARY_HEADER):
        table.add_column(h, justify="left" if i == 0 else "right")
    for row in summary_rows(result.metrics):
        table.add_row(*row)
    console.print(table)
    if write:
        chart = write_results(kb, result, out)
        console.print(f"Wrote [bold]{out}[/] and [bold]{chart}[/]")


def main() -> None:  # entry point for the `diagnose` script
    app()


if __name__ == "__main__":  # pragma: no cover
    main()

"""Command-line interface.

diagnose run        diagnose this machine's connection (or a demo scenario with --demo)
diagnose simulate   compare strategies on synthetic cases and update docs/RESULTS.md
diagnose report     re-render a saved JSON report as Markdown or HTML
diagnose scenarios  list the demo scenarios
diagnose serve      start the local web UI on 127.0.0.1
diagnose app        open the UI in its own window
"""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.live import Live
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
err = Console(stderr=True)


def _format_for(path: Path, explicit: str | None) -> str:
    fmt = explicit or {".html": "html", ".htm": "html", ".json": "json"}.get(path.suffix.lower(), "md")
    if fmt not in ("md", "html", "json"):
        raise typer.BadParameter("format must be md, html or json")
    return fmt


@app.command()
def version() -> None:
    """Print the version."""
    console.print(f"diagnose {__version__}")


@app.command()
def run(
    target: Annotated[
        str | None,
        typer.Option("--target", "-t", help="A specific site that isn't working, e.g. example.com."),
    ] = None,
    json_out: Annotated[
        bool, typer.Option("--json", help="Print the full report as JSON, no live view.")
    ] = False,
    report: Annotated[
        Path | None, typer.Option(help="Also write a ticket report (.md, .html or .json).")
    ] = None,
    report_format: Annotated[
        str | None, typer.Option("--format", help="Report format: md, html or json.")
    ] = None,
    allow_slow: Annotated[bool, typer.Option(help="Allow slow tests such as traceroute.")] = False,
    redact: Annotated[
        bool, typer.Option(help="Mask IPs, MACs, the Wi-Fi name and the hostname in output.")
    ] = False,
    lam: Annotated[
        float, typer.Option("--lambda", min=0.0, help="Cost weight λ: 0 ignores test duration.")
    ] = 1.0,
    threshold: Annotated[
        float, typer.Option(min=0.5, max=1.0, help="Stop when a cause reaches this.")
    ] = 0.90,
    budget: Annotated[float, typer.Option(min=5.0, help="Time budget in seconds.")] = 60.0,
    demo: Annotated[str | None, typer.Option(help="Run a demo scenario instead of real tests.")] = None,
    no_input: Annotated[bool, typer.Option(help="Never ask questions.")] = False,
    pace: Annotated[
        float, typer.Option(min=0.0, help="Demo only: fraction of real durations to wait.")
    ] = 0.5,
    run_all: Annotated[
        bool, typer.Option(hidden=True, help="Run every test (the fixed-checklist baseline used by the lab).")
    ] = False,
    learned: Annotated[
        bool, typer.Option(help="Start from priors learned from this computer's confirmed diagnoses.")
    ] = True,
) -> None:
    """Diagnose this machine's internet connection. Observes only: nothing is changed."""
    from diagnose.cli_view import LiveView, verdict_panel
    from diagnose.engine.session import NO_FAULT, Session
    from diagnose.probes import get_prober
    from diagnose.probes.base import Prober
    from diagnose.probes.fake import FakeProber, load_scenario
    from diagnose.report import build, render

    kb = load_knowledge()
    prober: Prober
    if demo:
        try:
            scenario = load_scenario(demo)
        except FileNotFoundError:
            err.print(f"[red]No demo scenario called {demo!r}.[/] Try [bold]diagnose scenarios[/].")
            raise typer.Exit(2) from None
        prober = FakeProber(scenario, kb, pace=0.0 if json_out else pace)
        target = target or scenario.target
        if not json_out:
            console.print(f"[bold]Demo:[/] {scenario.title}. [dim]{scenario.story.strip()}[/]\n")
    else:
        prober = get_prober()
    interactive = sys.stdin.isatty() and sys.stdout.isatty() and not (no_input or json_out or demo)
    if target is None and interactive:
        target = typer.prompt(
            "Is there a specific site that isn't working? (blank to skip)", default="", show_default=False
        )
    from diagnose.priors_store import PriorStore

    store = PriorStore()
    priors = None
    if learned and not demo and not run_all and store.total:
        priors = store.priors(kb.priors)
        if not json_out:
            console.print(
                f"[dim]Starting from priors learned from {store.total} confirmed diagnoses on this computer.[/]"
            )
    try:
        session = Session(
            kb,
            prober,
            target=target or None,
            priors=priors,
            config=(
                PolicyConfig(
                    threshold=1.0, min_ig=0.0, budget_s=max(budget, 900.0), lam=lam, allow_opt_in=allow_slow
                )
                if run_all
                else PolicyConfig(threshold=threshold, budget_s=budget, lam=lam, allow_opt_in=allow_slow)
            ),
        )
    except ValueError as exc:
        err.print(f"[red]{exc}[/]")
        raise typer.Exit(2) from None

    view = LiveView()
    if json_out:
        for _ in session.events():
            pass
    elif console.is_terminal:
        with Live(view.render(), console=console, refresh_per_second=8, transient=False) as live:
            for ev in session.events():
                view.feed(ev)
                live.update(view.render())
    else:  # plain output for logs and CI
        for ev in session.events():
            if ev.type == "chose":
                console.print(f"→ {ev.reason}")
            elif ev.type == "observed":
                s = ev.step
                effect = f" — {s.shift.describe()}" if s.shift else ""
                console.print(
                    f"  {s.index}. {s.test_name}: {s.outcome} ({s.duration:.1f} s) {s.summary}{effect}"
                )
    result = session.result
    assert result is not None
    doc = build(result, redact=redact)

    if json_out:
        sys.stdout.write(render(doc, "json"))
    else:
        console.print()
        console.print(verdict_panel(doc.result))
    if report is not None:
        fmt = _format_for(report, report_format)
        report.write_text(render(doc, fmt), encoding="utf-8")  # type: ignore[arg-type]
        (err if json_out else console).print(f"Report written to [bold]{report}[/]")
    if interactive and result.verdict.confident and result.verdict.hypothesis != NO_FAULT:
        answer = typer.prompt(
            "Once you've tried the fix: did it work? (y = remember this cause for next time, Enter to skip)",
            default="",
            show_default=False,
        )
        if answer.strip().lower() in ("y", "yes"):
            store.confirm(result.verdict.hypothesis, kb.priors)
            console.print("[dim]Remembered locally. Future diagnoses on this computer will start from it.[/]")


@app.command("report")
def report_cmd(
    source: Annotated[
        Path, typer.Argument(help="A JSON report written by `diagnose run --json` or --report x.json.")
    ],
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="Output file (.md, .html or .json).")
    ] = None,
    report_format: Annotated[str | None, typer.Option("--format")] = None,
    redact: Annotated[bool, typer.Option(help="Mask personal identifiers.")] = False,
) -> None:
    """Re-render a saved JSON report as Markdown or HTML (optionally redacted)."""
    from diagnose.report import ReportDoc, redact_doc, render

    doc = ReportDoc.model_validate_json(source.read_text(encoding="utf-8"))
    if redact and not doc.redacted:
        doc = redact_doc(doc)
    fmt = _format_for(out or Path("x.md"), report_format)
    text = render(doc, fmt)  # type: ignore[arg-type]
    if out:
        out.write_text(text, encoding="utf-8")
        console.print(f"Report written to [bold]{out}[/]")
    else:
        sys.stdout.write(text)


@app.command()
def scenarios() -> None:
    """List the demo scenarios (run one with `diagnose run --demo <id>`)."""
    from diagnose.probes.fake import list_scenarios

    table = Table(box=None)
    table.add_column("id", style="bold")
    table.add_column("Title")
    table.add_column("True cause", style="dim")
    for s in list_scenarios():
        table.add_row(s.id, s.title, s.truth)
    console.print(table)


@app.command()
def simulate(
    cases: Annotated[int, typer.Option(min=1, help="Number of synthetic cases.")] = 10_000,
    seed: Annotated[int, typer.Option(help="Random seed: same seed, same numbers.")] = 42,
    p_target: Annotated[
        float, typer.Option(min=0.0, max=1.0, help="Share of cases with a named site.")
    ] = 0.3,
    noise: Annotated[float, typer.Option(min=0.0, max=1.0, help="Chance each outcome is randomised.")] = 0.0,
    sweep: Annotated[
        int, typer.Option(min=0, help="Cases per noise level in the robustness table (0 = skip).")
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
    command = f"diagnose simulate --cases {cases} --seed {seed}"
    for flag, value, default in (
        ("--p-target", p_target, 0.3),
        ("--noise", noise, 0.0),
        ("--sweep", sweep, 2_000),
        ("--lambda", lam, 1.0),
        ("--threshold", threshold, 0.90),
    ):
        if value != default:
            command += f" {flag} {value}"
    with console.status(f"Simulating {cases:,} cases…"):
        result = run_simulation(
            kb,
            cases,
            seed,
            p_target=p_target,
            noise=noise,
            config=PolicyConfig(lam=lam, threshold=threshold),
            sweep_cases=sweep,
            command=command,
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


@app.command()
def learn(
    confirm: Annotated[
        str | None, typer.Option(help="Record a confirmed cause by id, e.g. gateway_down.")
    ] = None,
    reset: Annotated[bool, typer.Option(help="Forget everything learned on this computer.")] = False,
) -> None:
    """Show or edit the priors learned from confirmed diagnoses (stored only on this computer)."""
    from diagnose.priors_store import PriorStore

    kb = load_knowledge()
    store = PriorStore()
    if reset:
        store.reset()
        console.print("Learned priors cleared.")
        return
    if confirm:
        try:
            store.confirm(confirm, kb.priors)
        except ValueError:
            err.print(f"[red]Unknown cause {confirm!r}.[/] Known: {', '.join(kb.hypothesis_ids)}")
            raise typer.Exit(2) from None
    learned = store.priors(kb.priors)
    table = Table(title=f"{store.total} confirmed diagnoses · {store.path}")
    table.add_column("Cause")
    table.add_column("Confirmed", justify="right")
    table.add_column("Default prior", justify="right")
    table.add_column("Learned prior", justify="right")
    for h in kb.hypotheses:
        table.add_row(
            h.name, str(store.counts.get(h.id, 0)), f"{kb.priors[h.id]:.1%}", f"{learned[h.id]:.1%}"
        )
    console.print(table)


@app.command("capture-fixtures")
def capture_fixtures(
    out: Annotated[Path, typer.Option("--out", "-o", help="Folder to write the raw outputs to.")] = Path(
        "captured"
    ),
) -> None:
    """Save the raw output of the read-only commands the probes use (redacted), to replace test fixtures."""
    from diagnose.probes.capture import capture

    files = capture(out)
    console.print(f"Wrote {len(files)} files to [bold]{out}[/]. Review them before sharing.")


@app.command()
def serve(
    port: Annotated[int, typer.Option(min=1024, max=65535)] = 8765,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open the browser.")] = True,
) -> None:
    """Start the local web UI on http://127.0.0.1 (never on other interfaces)."""
    import threading
    import webbrowser

    import uvicorn

    from diagnose.api import create_app

    url = f"http://127.0.0.1:{port}/"
    console.print(f"Diagnose web UI on [bold]{url}[/] (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


@app.command("app")
def desktop_app() -> None:
    """Open Diagnose in its own window (or in the browser if a window isn't available)."""
    from diagnose.desktop import run_app

    run_app()


def _force_utf8_output() -> None:
    """Write UTF-8 even when output is redirected.

    On Windows, a pipe or file gets the legacy code page (cp1252), which can't encode characters such as the
    arrows and bars in the live view: `diagnose run > log.txt` would crash, and `--json` would not be UTF-8.
    """
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main() -> None:  # entry point for the `diagnose` script
    _force_utf8_output()
    app()


if __name__ == "__main__":  # pragma: no cover
    main()

"""The live terminal view for `diagnose run`: probability bars, the test history and the verdict box.

Bars always carry their number, so meaning never depends on colour alone.
"""

from __future__ import annotations

from rich.console import Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from diagnose.engine.session import (
    BeliefItem,
    ChoseEvent,
    Event,
    ObservedEvent,
    SessionResult,
    StartedEvent,
)

BAR_WIDTH = 28
OUTCOME_STYLE = {
    "ok": "green", "up": "green", "clean": "green", "good": "green", "strong": "green", "dhcp_ok": "green",
    "static_ok": "green", "none": "default", "beyond": "green",
    "fail": "red", "down": "red", "bad": "red", "redirected": "yellow", "tls_error": "red", "skewed": "red",
    "mismatch": "red", "apipa": "red", "weak": "yellow", "very_weak": "red", "degraded": "yellow", "slow": "yellow",
    "disconnected": "red", "static_suspect": "yellow", "proxy_set": "yellow", "vpn_active": "yellow",
    "inconclusive": "dim", "not_applicable": "dim", "not_wifi": "default", "local": "red", "isp": "yellow",
}  # fmt: skip


def bar(p: float, width: int = BAR_WIDTH) -> Text:
    filled = max(0.0, min(1.0, p)) * width
    full = int(filled)
    partial = " ▏▎▍▌▋▊▉"[int((filled - full) * 8)] if full < width else ""
    fill = "█" * full + (partial if partial.strip() else "")
    t = Text(fill, style="bold blue")
    t.append("·" * (width - len(fill)), style="dim")
    return t


def belief_table(items: list[BeliefItem], n: int = 5) -> Table:
    t = Table.grid(padding=(0, 1))
    t.add_column(justify="right", width=5)
    t.add_column()
    t.add_column()
    for b in items[:n]:
        t.add_row(f"{b.p:.0%}", bar(b.p), b.name)
    return t


class LiveView:
    """Accumulates events and renders the current state."""

    def __init__(self) -> None:
        self.belief: list[BeliefItem] = []
        self.history: list[ObservedEvent] = []
        self.current: ChoseEvent | None = None
        self.target: str | None = None

    def feed(self, ev: Event) -> None:
        if isinstance(ev, StartedEvent):
            self.belief = ev.hypotheses
            self.target = ev.target
        elif isinstance(ev, ChoseEvent):
            self.current = ev
        elif isinstance(ev, ObservedEvent):
            self.history.append(ev)
            self.belief = ev.belief
            self.current = None

    def render(self) -> RenderableType:
        parts: list[RenderableType] = [
            Panel(
                belief_table(self.belief), title="Most likely causes", title_align="left", border_style="blue"
            )
        ]
        hist = Table(box=None, show_header=True, header_style="bold", pad_edge=False)
        hist.add_column("#", justify="right", width=2)
        hist.add_column("Test")
        hist.add_column("Result")
        hist.add_column("Time", justify="right")
        hist.add_column("Effect", overflow="fold")
        for ev in self.history:
            s = ev.step
            effect = s.shift.describe() if s.shift else ""
            hist.add_row(
                str(s.index),
                s.test_name,
                Text(s.outcome, style=OUTCOME_STYLE.get(s.outcome, "default")),
                f"{s.duration:.1f}s",
                effect,
            )
        if self.history:
            parts.append(hist)
        if self.current:
            parts.append(Text(f"→ {self.current.reason}  (running…)", style="italic cyan"))
        return Group(*parts)


def verdict_panel(result: SessionResult) -> Panel:
    v = result.verdict
    lines: list[RenderableType] = []
    head = Text(v.headline if v.confident else v.message, style="bold")
    lines.append(head)
    lines.append(
        Text(
            f"\n{v.name} · confidence {v.confidence:.0%} · {len(result.steps)} tests in {result.elapsed_s:.1f} s",
            style="dim",
        )
    )
    if not v.confident:
        lines.append(Text("\nMost likely causes:", style="bold"))
        lines.append(belief_table(v.top, 3))
        lines.append(Text("\nCheck by hand:", style="bold"))
        for c in v.human_checks:
            lines.append(Text(f"  • {c.strip()}"))
    if v.evidence:
        lines.append(Text("\nEvidence:", style="bold"))
        for e in v.evidence:
            mark = "+" if e.supports else "−"
            lines.append(Text(f"  {mark} {e.test_name}: {e.outcome} — {e.summary}"))
    lines.append(Text("\nWhat to do:", style="bold"))
    for i, step in enumerate(v.fixes, 1):
        lines.append(Text(f"  {i}. {step}"))
    if v.owner_note:
        lines.append(Text(f"\nWho to contact: {v.owner_note}", style="italic"))
    if v.next_steps:
        lines.append(Text("\nIf that doesn't work:", style="bold"))
        for s in v.next_steps:
            lines.append(Text(f"  • {s}"))
    style = "green" if v.confident else "yellow"
    title = "Verdict" if v.confident else "Verdict (not sure)"
    return Panel(Group(*lines), title=title, title_align="left", border_style=style)

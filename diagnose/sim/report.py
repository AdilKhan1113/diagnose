"""Turn simulator metrics into the printed table, the RESULTS.md section and one SVG chart."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from html import escape

from diagnose.knowledge.loader import KnowledgeBase
from diagnose.sim.evaluate import Metrics

# Reference palette slot 1 for the strategy being evaluated; a neutral grey for the baselines.
HIGHLIGHT = "#257de0"
BASELINE = "#a3a3a3"
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e5e5e5"
SURFACE = "#ffffff"


@dataclass(frozen=True)
class RunInfo:
    cases: int
    seed: int
    p_target: float
    noise: float
    command: str


def summary_rows(metrics: Mapping[str, Metrics]) -> list[list[str]]:
    rows = []
    for name, m in metrics.items():
        rows.append(
            [
                name,
                f"{m.top1_rate:.1%}",
                f"{m.top3_rate:.1%}",
                f"{m.mean_tests:.2f}",
                f"{m.mean_seconds:.1f}",
            ]
        )
    return rows


SUMMARY_HEADER = ["Strategy", "Top-1 accuracy", "Top-3 accuracy", "Mean tests", "Mean seconds"]


def md_table(header: Sequence[str], rows: Sequence[Sequence[str]], align: str | None = None) -> str:
    align = align or ("l" + "r" * (len(header) - 1))
    sep = ["---:" if a == "r" else ":---" for a in align]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(sep) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def per_hypothesis_table(kb: KnowledgeBase, metrics: Mapping[str, Metrics]) -> str:
    names = list(metrics)
    rows = []
    for h in kb.hypotheses:
        first = metrics[names[0]]
        n = first.per_truth[h.id]
        if n == 0:
            continue
        cells = [f"{h.name} (`{h.id}`)", str(n)]
        for name in names:
            acc = metrics[name].accuracy_for(h.id)
            cells.append("–" if acc is None else f"{acc:.0%}")
        rows.append(cells)
    return md_table(["True cause", "Cases", *names], rows)


def confusion_table(kb: KnowledgeBase, m: Metrics) -> str:
    ids = [h.id for h in kb.hypotheses if m.per_truth[h.id] > 0 or any(p == h.id for _, p in m.confusion)]
    short = {h: f"`{h}`" for h in ids}
    header = ["truth ↓ / guess →", *[short[h] for h in ids]]
    rows = []
    for t in ids:
        cells = [short[t]]
        for p in ids:
            c = m.confusion[(t, p)]
            cells.append(f"**{c}**" if t == p and c else (str(c) if c else "·"))
        rows.append(cells)
    return md_table(header, rows, align="l" + "r" * len(ids))


def confusions_list(kb: KnowledgeBase, metrics: Mapping[str, Metrics]) -> str:
    lines = []
    for name, m in metrics.items():
        top = m.top_confusions(3)
        if not top:
            lines.append(f"- **{name}:** no mistakes.")
            continue
        parts = [f"{kb.hypothesis(t).name} → {kb.hypothesis(p).name} ({c})" for t, p, c in top]
        lines.append(f"- **{name}:** " + "; ".join(parts))
    return "\n".join(lines)


def svg_chart(metrics: Mapping[str, Metrics], highlight: str, title: str) -> str:
    """Three small-multiple panels (accuracy, tests, seconds) sharing one row per strategy.

    Separate panels rather than a dual axis: the three measures have different units.
    """
    panels: list[tuple[str, Callable[[Metrics], float], Callable[[float], str], float | None]] = [
        ("Top-1 accuracy", lambda m: m.top1_rate * 100, lambda v: f"{v:.1f}%", 100.0),
        ("Mean tests run", lambda m: m.mean_tests, lambda v: f"{v:.1f}", None),
        ("Mean seconds", lambda m: m.mean_seconds, lambda v: f"{v:.1f} s", None),
    ]
    names = list(metrics)
    label_w, panel_w, gap, bar_h, row_h = 190, 200, 36, 16, 30
    top, bottom = 64, 28
    width = label_w + len(panels) * panel_w + (len(panels) - 1) * gap + 24
    height = top + row_h * len(names) + bottom
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="system-ui, -apple-system, Segoe UI, sans-serif" '
        f'role="img" aria-label="{escape(title)}">',
        f"<title>{escape(title)}</title>",
        f'<rect width="{width}" height="{height}" fill="{SURFACE}"/>',
        f'<text x="16" y="24" font-size="15" font-weight="600" fill="{TEXT}">{escape(title)}</text>',
    ]
    for i, name in enumerate(names):
        y = top + i * row_h + row_h / 2
        weight = "600" if name == highlight else "400"
        out.append(
            f'<text x="{label_w - 12}" y="{y + 4:.1f}" font-size="12" text-anchor="end" '
            f'font-weight="{weight}" fill="{TEXT}">{escape(name)}</text>'
        )
    for p, (ptitle, value, fmt, fixed_max) in enumerate(panels):
        x0 = label_w + p * (panel_w + gap)
        vals = [value(metrics[n]) for n in names]
        vmax = fixed_max or (max(vals) * 1.15 if max(vals) > 0 else 1.0)
        out.append(f'<text x="{x0}" y="50" font-size="12" fill="{TEXT_2}">{escape(ptitle)}</text>')
        out.append(
            f'<line x1="{x0}" y1="{top - 4}" x2="{x0}" y2="{top + row_h * len(names)}" '
            f'stroke="{GRID}" stroke-width="1"/>'
        )
        usable = panel_w - 56  # room for the value label at the bar end
        for i, (n, v) in enumerate(zip(names, vals, strict=True)):
            y = top + i * row_h + (row_h - bar_h) / 2
            w = max(usable * v / vmax, 2.0)
            colour = HIGHLIGHT if n == highlight else BASELINE
            # Rounded data end only: a square-cornered rect under a rounded one keeps the baseline flat.
            out.append(
                f'<rect x="{x0}" y="{y:.1f}" width="{min(w, 4):.1f}" height="{bar_h}" fill="{colour}"/>'
            )
            out.append(
                f'<rect x="{x0}" y="{y:.1f}" width="{w:.1f}" height="{bar_h}" rx="4" fill="{colour}">'
                f"<title>{escape(n)}: {escape(fmt(v))}</title></rect>"
            )
            out.append(
                f'<text x="{x0 + w + 6:.1f}" y="{y + bar_h - 3:.1f}" font-size="11" '
                f'fill="{TEXT}">{escape(fmt(v))}</text>'
            )
    out.append("</svg>")
    return "\n".join(out)


def results_section(
    kb: KnowledgeBase,
    info: RunInfo,
    metrics: Mapping[str, Metrics],
    highlight: str,
    chart_path: str,
    noise_sweep: Mapping[float, Mapping[str, Metrics]] | None = None,
) -> str:
    diag = metrics[highlight]
    parts = [
        "## Simulator",
        "",
        f"Generated by `{info.command}`: {info.cases:,} synthetic cases, seed {info.seed}, a named site "
        f"in {info.p_target:.0%} of cases, extra outcome noise {info.noise:.0%}, machines 70% Windows, 20% macOS, "
        "10% Linux. Every strategy sees the same cases.",
        "",
        "> **Read this with care.** Cases are sampled from the same likelihood tables Diagnose reasons "
        "with, so the simulator measures the strategy *given that the model is right*. It flatters the "
        "model. The Fault Lab section below, where real faults are injected into a real network stack, "
        "is the honest test.",
        "",
        md_table(SUMMARY_HEADER, summary_rows(metrics)),
        "",
        f"![Accuracy, tests and time per strategy]({chart_path})",
        "",
        "How the strategies differ:",
        "",
        "- **Diagnose** picks each next test by expected information gain per second and stops at 90% "
        "confidence, when no test is worth running, or at the 60-second budget.",
        "- **Diagnose, λ = 0** ignores cost and picks the most informative test regardless of time.",
        "- **Fixed checklist** runs every applicable test in a technician's order (link → addressing → "
        "routing → DNS → web → quality) and then takes the most likely cause, using the same Bayes "
        "engine. It sees all the evidence, so its accuracy is a ceiling for the time it spends.",
        "- **Decision tree** is a hand-written helpdesk flowchart: it reads one result at a time and "
        "jumps to the first matching conclusion. Its top-3 uses the short list each leaf names.",
        "",
        _calibration(diag),
        "",
        "### Most common mistakes",
        "",
        confusions_list(kb, metrics),
        "",
        "### Accuracy by true cause",
        "",
        per_hypothesis_table(kb, metrics),
        "",
    ]
    if noise_sweep:
        names = list(next(iter(noise_sweep.values())))
        rows = []
        for noise, ms in noise_sweep.items():
            rows.append([f"{noise:.0%}", *[f"{ms[n].top1_rate:.1%}" for n in names]])
        parts += [
            "### Robustness to noise the model doesn't know about",
            "",
            "Each outcome is replaced by a uniformly random one with the given probability. Top-1 "
            f"accuracy, {next(iter(next(iter(noise_sweep.values())).values())).n:,} cases per row:",
            "",
            md_table(["Extra noise", *names], rows),
            "",
        ]
    parts += [
        "<details><summary>Confusion matrix for Diagnose (rows: true cause, columns: verdict)</summary>",
        "",
        confusion_table(kb, diag),
        "",
        "</details>",
    ]
    return "\n".join(parts)


def _calibration(m: Metrics) -> str:
    """Is "I'm sure" trustworthy? Accuracy split by whether Diagnose claimed confidence."""
    share, sure, unsure = m.confident_share, m.accuracy_when_confident, m.accuracy_when_unsure
    if share is None:
        return ""
    text = f"Diagnose reached its 90% confidence threshold in {share:.1%} of cases"
    if sure is not None:
        text += f", and was right {sure:.1%} of the time when it did"
    if unsure is not None:
        text += (
            f". When it stopped unsure (and said so, listing its top three), its first guess was right "
            f"{unsure:.1%} of the time"
        )
    return text + "."

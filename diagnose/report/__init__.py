"""Ticket-ready reports: Markdown (paste into a ticket), HTML (attach or print) and JSON (machine-readable).

Nothing is uploaded anywhere: reports are written to a local file or printed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel

from diagnose import __version__
from diagnose.config import Endpoints, load_endpoints
from diagnose.engine.session import SessionResult
from diagnose.report.redact import Redactor, collect_secrets

Format = Literal["md", "html", "json"]
PRIVACY = (
    "Generated locally by Diagnose. Nothing was uploaded: the only network traffic was the listed "
    "test requests to well-known public endpoints, the default gateway and the site named (if any)."
)
STOP_TEXT = {
    "confident": "confident",
    "no_informative_test": "no remaining test could tell the causes apart",
    "budget": "time budget used up",
}


class ReportDoc(BaseModel):
    tool: str
    generated_at: datetime
    redacted: bool
    result: SessionResult


def build(result: SessionResult, redact: bool = False, endpoints: Endpoints | None = None) -> ReportDoc:
    doc = ReportDoc(
        tool=f"Diagnose {__version__}", generated_at=datetime.now(UTC), redacted=False, result=result
    )
    return redact_doc(doc, endpoints) if redact else doc


def redact_doc(doc: ReportDoc, endpoints: Endpoints | None = None) -> ReportDoc:
    eps = endpoints or load_endpoints()
    data = doc.model_dump(mode="json")
    r = Redactor(keep_ips=eps.well_known_ips(), secrets=collect_secrets(data))
    data["result"] = r.value(data["result"])
    data["redacted"] = True
    return ReportDoc.model_validate(data)


def render(doc: ReportDoc, fmt: Format) -> str:
    if fmt == "json":
        return json.dumps(doc.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    if fmt == "html":
        from diagnose.report.html import to_html

        return to_html(doc)
    return to_markdown(doc)


def _fmt_value(v: Any) -> str:
    if isinstance(v, dict):
        return ", ".join(f"{k}={_fmt_value(x)}" for k, x in v.items())
    if isinstance(v, list):
        return ", ".join(_fmt_value(x) for x in v) if v else "–"
    return str(v)


def md_cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def to_markdown(doc: ReportDoc) -> str:
    r = doc.result
    v = r.verdict
    plat = r.platform
    out: list[str] = [
        "# Network diagnosis report",
        "",
        f"**Generated:** {doc.generated_at:%Y-%m-%d %H:%M UTC} · **Tool:** {doc.tool}"
        + (" · **Redacted:** yes" if doc.redacted else ""),
        f"**System:** {plat.get('os', r.os_family)} · **Host:** {plat.get('hostname', '–')}"
        + (f" · **Site reported:** {r.target}" if r.target else ""),
        "",
        "## Verdict",
        "",
        f"**{v.name}** — confidence {v.confidence:.0%} ({STOP_TEXT[v.stop_reason.value]}; "
        f"{len(r.steps)} tests, {r.elapsed_s:.1f} s).",
        "",
        v.message,
        "",
    ]
    if not v.confident:
        out += ["Most likely causes:", ""]
        out += [f"1. {b.name} — {b.p:.0%}" for b in v.top]
        out += ["", "What to check by hand:", ""]
        out += [f"- {c.strip()}" for c in v.human_checks]
        out.append("")
    out += ["## What to do", ""]
    out += [f"{i}. {step}" for i, step in enumerate(v.fixes, 1)]
    if v.owner_note:
        out += ["", f"> **Who to contact:** {v.owner_note}"]
    if v.next_steps:
        out += ["", "**If that doesn't work:**", ""]
        out += [f"- {s}" for s in v.next_steps]
    if v.technical:
        out += ["", "<details><summary>Technical detail</summary>", ""]
        out += [f"- {t}" for t in v.technical]
        out += ["", "</details>"]
    out += ["", "## Evidence", ""]
    for e in v.evidence:
        direction = "supports" if e.supports else "argues against"
        out.append(
            f"- **{e.test_name}: {e.outcome}** — {e.summary} (×{e.ratio:.1f}, {direction} this verdict)"
        )
    out += [
        "",
        "## Tests run",
        "",
        "| # | Test | Result | Time | Details |",
        "| ---: | :--- | :--- | ---: | :--- |",
    ]
    for s in r.steps:
        details = s.summary + (f" (error: {s.error})" if s.error else "")
        out.append(f"| {s.index} | {s.test_name} | {s.outcome} | {s.duration:.1f} s | {md_cell(details)} |")
    out += ["", "## All causes considered", "", "| Cause | Probability |", "| :--- | ---: |"]
    out += [f"| {b.name} | {b.p:.1%} |" for b in r.belief]
    out += ["", "## System details", ""]
    if plat.get("adapters"):
        out += ["| Adapter | Type | Link | IPv4 | MAC |", "| :--- | :--- | :--- | :--- | :--- |"]
        for a in plat["adapters"]:
            out.append(
                f"| {md_cell(str(a.get('name')))} | {a.get('kind')} | {'up' if a.get('up') else 'down'} | "
                f"{_fmt_value(a.get('ipv4', []))} | {a.get('mac') or '–'} |"
            )
        out.append("")
    for key, label in (
        ("active_adapter", "Active adapter"),
        ("default_gateway", "Default gateway"),
        ("dns_servers", "DNS servers"),
    ):
        if key in plat:
            out.append(f"- **{label}:** {_fmt_value(plat[key]) if plat[key] else '–'}")
    out += ["", "<details><summary>Raw values for every test</summary>", ""]
    for s in r.steps:
        out.append(f"**{s.index}. {s.test_name}** (`{s.test_id}` → `{s.outcome}`)")
        out.append("")
        if s.raw:
            out += [f"- `{k}`: {md_cell(_fmt_value(x))}" for k, x in s.raw.items()]
        else:
            out.append("- (no raw values)")
        out.append("")
    out += ["</details>", "", "---", "", f"_{PRIVACY}_", ""]
    return "\n".join(out)

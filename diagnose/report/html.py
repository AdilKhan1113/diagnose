"""A self-contained HTML report: no external CSS, fonts or scripts, so it works offline and prints well."""

from __future__ import annotations

from html import escape

from diagnose.report import PRIVACY, STOP_TEXT, ReportDoc, _fmt_value

CSS = """
:root { color-scheme: light dark; --bg:#ffffff; --fg:#191919; --muted:#666666; --line:#e5e5e5;
  --bar:#257de0; --track:#eef2f7; --ok:#008a17; --warn:#b35c00; }
@media (prefers-color-scheme: dark) { :root { --bg:#191919; --fg:#efefef; --muted:#9c9c9c; --line:#333333;
  --bar:#338ced; --track:#262c33; --ok:#0aac23; --warn:#e7a14a; } }
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 860px; padding: 32px 20px 64px; font: 15px/1.5 system-ui, -apple-system,
  "Segoe UI", sans-serif; background: var(--bg); color: var(--fg); }
h1 { font-size: 22px; margin: 0 0 4px; } h2 { font-size: 17px; margin: 32px 0 8px; }
.meta { color: var(--muted); font-size: 13px; }
.verdict { border: 1px solid var(--line); border-radius: 8px; padding: 16px 20px; margin-top: 20px; }
.verdict .name { font-size: 18px; font-weight: 600; }
.badge { display: inline-block; font-size: 12px; padding: 1px 8px; border-radius: 10px; border: 1px solid currentColor; }
.badge.ok { color: var(--ok); } .badge.unsure { color: var(--warn); }
table { border-collapse: collapse; width: 100%; font-size: 14px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: top; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.bar { display: flex; align-items: center; gap: 8px; }
.bar span.track { flex: 1; height: 10px; background: var(--track); border-radius: 4px; overflow: hidden; }
.bar span.fill { display: block; height: 100%; background: var(--bar); border-radius: 0 4px 4px 0; }
code { font-size: 13px; } details { margin-top: 8px; } .privacy { color: var(--muted); font-size: 13px; margin-top: 40px; }
@media print { body { padding: 0; } details { display: block; } details > * { display: block; } }
"""


def to_html(doc: ReportDoc) -> str:
    r = doc.result
    v = r.verdict
    p = r.platform
    e = escape
    badge = (
        f'<span class="badge ok">confident · {v.confidence:.0%}</span>'
        if v.confident
        else f'<span class="badge unsure">not sure · {v.confidence:.0%}</span>'
    )
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Network diagnosis: {e(v.name)}</title><style>{CSS}</style></head><body>",
        "<h1>Network diagnosis report</h1>",
        f'<div class="meta">{doc.generated_at:%Y-%m-%d %H:%M UTC} · {e(doc.tool)} · {e(str(p.get("os", r.os_family)))}'
        f" · host {e(str(p.get('hostname', '–')))}"
        + (f" · site reported: {e(r.target)}" if r.target else "")
        + (" · redacted" if doc.redacted else "")
        + "</div>",
        '<section class="verdict" aria-label="Verdict">',
        f'<div class="name">{e(v.name)} {badge}</div>',
        f"<p>{e(v.message)}</p>",
        f'<div class="meta">Stopped: {e(STOP_TEXT[v.stop_reason.value])} · {len(r.steps)} tests · {r.elapsed_s:.1f} s</div>',
        "</section>",
    ]
    if not v.confident:
        parts.append("<h2>What to check by hand</h2><ul>")
        parts += [f"<li>{e(c.strip())}</li>" for c in v.human_checks]
        parts.append("</ul>")
    parts.append("<h2>What to do</h2><ol>")
    parts += [f"<li>{e(s)}</li>" for s in v.fixes]
    parts.append("</ol>")
    if v.owner_note:
        parts.append(f"<p><strong>Who to contact:</strong> {e(v.owner_note)}</p>")
    if v.next_steps:
        parts.append("<p><strong>If that doesn't work:</strong></p><ul>")
        parts += [f"<li>{e(s)}</li>" for s in v.next_steps]
        parts.append("</ul>")
    if v.technical:
        parts.append("<details><summary>Technical detail</summary><ul>")
        parts += [f"<li>{e(t)}</li>" for t in v.technical]
        parts.append("</ul></details>")
    parts.append("<h2>Evidence</h2><ul>")
    for ev in v.evidence:
        direction = "supports" if ev.supports else "argues against"
        parts.append(
            f"<li><strong>{e(ev.test_name)}: {e(ev.outcome)}</strong> — {e(ev.summary)} "
            f'<span class="meta">(×{ev.ratio:.1f}, {direction} this verdict)</span></li>'
        )
    parts.append("</ul>")
    parts.append(
        '<h2>Tests run</h2><table><thead><tr><th class="num">#</th><th>Test</th><th>Result</th>'
        '<th class="num">Time</th><th>Details</th></tr></thead><tbody>'
    )
    for s in r.steps:
        details = e(s.summary) + (f' <span class="meta">(error: {e(s.error)})</span>' if s.error else "")
        parts.append(
            f'<tr><td class="num">{s.index}</td><td>{e(s.test_name)}</td><td><code>{e(s.outcome)}</code></td>'
            f'<td class="num">{s.duration:.1f} s</td><td>{details}</td></tr>'
        )
    parts.append("</tbody></table>")
    parts.append(
        '<h2>All causes considered</h2><table><thead><tr><th>Cause</th><th class="num">Probability</th>'
        "</tr></thead><tbody>"
    )
    for b in r.belief:
        width = max(b.p * 100, 0.5)
        parts.append(
            f'<tr><td>{e(b.name)}</td><td class="num"><div class="bar"><span class="track" aria-hidden="true">'
            f'<span class="fill" style="width:{width:.1f}%"></span></span>{b.p:.1%}</div></td></tr>'
        )
    parts.append("</tbody></table>")
    if p.get("adapters"):
        parts.append(
            "<h2>System details</h2><table><thead><tr><th>Adapter</th><th>Type</th><th>Link</th><th>IPv4</th>"
            "<th>MAC</th></tr></thead><tbody>"
        )
        for a in p["adapters"]:
            parts.append(
                f"<tr><td>{e(str(a.get('name')))}</td><td>{e(str(a.get('kind')))}</td>"
                f"<td>{'up' if a.get('up') else 'down'}</td><td>{e(_fmt_value(a.get('ipv4', [])))}</td>"
                f"<td>{e(str(a.get('mac') or '–'))}</td></tr>"
            )
        parts.append("</tbody></table>")
        parts.append(
            f'<p class="meta">Default gateway: {e(str(p.get("default_gateway") or "–"))} · '
            f"DNS servers: {e(_fmt_value(p.get('dns_servers') or []))}</p>"
        )
    parts.append("<details><summary>Raw values for every test</summary>")
    for s in r.steps:
        parts.append(
            f"<p><strong>{s.index}. {e(s.test_name)}</strong> <code>{e(s.test_id)} → {e(s.outcome)}</code></p><ul>"
        )
        parts += [f"<li><code>{e(str(k))}</code>: {e(_fmt_value(x))}</li>" for k, x in s.raw.items()] or [
            "<li>(none)</li>"
        ]
        parts.append("</ul>")
    parts.append("</details>")
    parts.append(f'<p class="privacy">{e(PRIVACY)}</p></body></html>')
    return "\n".join(parts) + "\n"

import { useEffect, useRef, useState } from "react";
import { fetchReport } from "../api";
import type { SessionResult } from "../types";
import { BeliefBars } from "./BeliefBars";
import { pct } from "../state";

interface Props {
  result: SessionResult;
  sessionId: string;
  truthName?: string | null;
}

export function VerdictCard({ result, sessionId, truthName = null }: Props) {
  const v = result.verdict;
  const [redact, setRedact] = useState(true);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");

  // Safari and the macOS app only allow copying during the click itself, so the text has to be there already.
  const ready = useRef<{ key: string; text: string } | null>(null);
  const reportKey = `${sessionId}:${redact}`;
  useEffect(() => {
    let current = true;
    fetchReport(sessionId, "md", redact)
      .then((text) => {
        if (current) ready.current = { key: reportKey, text };
      })
      .catch(() => {}); // the click tries again and reports a failure
    return () => {
      current = false;
    };
  }, [sessionId, redact, reportKey]);

  async function copyReport() {
    try {
      const text =
        ready.current?.key === reportKey ? ready.current.text : await fetchReport(sessionId, "md", redact);
      await navigator.clipboard.writeText(text);
      setCopyState("copied");
    } catch {
      setCopyState("failed");
    }
  }

  const downloadHref = `/api/sessions/${sessionId}/report?format=html&redact=${redact}`;
  return (
    <section className={`verdict ${v.confident ? "is-confident" : "is-unsure"}`} aria-labelledby="verdict-title">
      <p className="eyebrow">
        {v.confident ? "Verdict" : "Best guess (not sure)"} · {pct(v.confidence)} confidence · {result.steps.length}{" "}
        tests in {result.elapsed_s.toFixed(1)} s
      </p>
      <h2 id="verdict-title">{v.confident ? v.headline : v.message}</h2>
      <p className="muted">{v.name}</p>
      {truthName && (
        <p className="small">
          Demo answer: <strong>{truthName}</strong>
          {truthName === v.name ? " — correct." : " — Diagnose got this one wrong."}
        </p>
      )}

      {!v.confident && (
        <>
          <h3>Most likely causes</h3>
          <BeliefBars belief={v.top} limit={3} />
          <h3>Check by hand</h3>
          <ul>
            {v.human_checks.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </>
      )}

      <h3>What to do</h3>
      <ol className="fixes">
        {v.fixes.map((f) => (
          <li key={f}>{f}</li>
        ))}
      </ol>
      {v.owner_note && (
        <p className="note">
          <strong>Who to contact:</strong> {v.owner_note}
        </p>
      )}
      {v.next_steps.length > 0 && (
        <details>
          <summary>If that doesn't work</summary>
          <ul>
            {v.next_steps.map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
        </details>
      )}
      {v.technical.length > 0 && (
        <details>
          <summary>Technical detail</summary>
          <ul>
            {v.technical.map((t) => (
              <li key={t}>
                <code>{t}</code>
              </li>
            ))}
          </ul>
        </details>
      )}

      <h3>Evidence</h3>
      <ul className="evidence">
        {v.evidence.map((e) => (
          <li key={e.test_id}>
            <span aria-hidden="true">{e.supports ? "+" : "−"}</span>{" "}
            <strong>
              {e.test_name}: {e.outcome.replace(/_/g, " ")}
            </strong>{" "}
            — {e.summary}{" "}
            <span className="muted small">
              (×{e.ratio.toFixed(1)}, {e.supports ? "supports" : "argues against"} this verdict)
            </span>
          </li>
        ))}
      </ul>

      <div className="actions">
        <button type="button" className="primary" onClick={copyReport}>
          Copy ticket report
        </button>
        <a className="button" href={downloadHref} download="diagnose-report.html">
          Download HTML report
        </a>
        <label className="check">
          <input type="checkbox" checked={redact} onChange={(e) => setRedact(e.target.checked)} /> Hide IP
          addresses, MACs, Wi-Fi name and computer name
        </label>
        <span role="status" aria-live="polite" className="small">
          {copyState === "copied" && "Report copied. Paste it into your ticket."}
          {copyState === "failed" && "Couldn't copy. Use the download instead."}
        </span>
      </div>
    </section>
  );
}

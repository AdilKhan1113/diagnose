import type { ChoseEvent, Step } from "../types";
import { outcomeTone, pct } from "../state";
import { WhyThisTest } from "./WhyThisTest";

const ICON = { good: "✓", bad: "✕", warn: "!", neutral: "·" } as const;

function Outcome({ outcome }: { outcome: string }) {
  const tone = outcomeTone(outcome);
  return (
    <span className={`chip chip-${tone}`}>
      <span aria-hidden="true">{ICON[tone]}</span> {outcome.replace(/_/g, " ")}
    </span>
  );
}

function shiftText(step: Step): string | null {
  const s = step.shift;
  if (!s) return null;
  const verb = s.kind === "ruled_out" ? "ruled out" : s.kind;
  return `${verb} “${s.name}” (${pct(s.before)} → ${pct(s.after)})`;
}

export function Timeline({ steps, current }: { steps: Step[]; current: ChoseEvent | null }) {
  if (steps.length === 0 && !current) return null;
  return (
    <ol className="timeline" aria-label="Tests run so far">
      {steps.map((s) => (
        <li key={s.index} className="tl-item">
          <div className="tl-head">
            <span className="tl-index">{s.index}</span>
            <strong>{s.test_name}</strong>
            <Outcome outcome={s.outcome} />
            <span className="muted small">{s.duration.toFixed(1)} s</span>
          </div>
          <div className="tl-body">
            <p>{s.summary}</p>
            {shiftText(s) && <p className="muted small">→ {shiftText(s)}</p>}
            {s.error && <p className="muted small">Could not complete: {s.error}</p>}
            <WhyThisTest testName={s.test_name} reason={s.reason} ranking={s.ranking} chosen={s.test_id} />
          </div>
        </li>
      ))}
      {current && (
        <li className="tl-item is-running" aria-busy="true">
          <div className="tl-head">
            <span className="tl-index">{current.index}</span>
            <strong>{current.test_name}</strong>
            <span className="chip chip-neutral">
              <span className="spinner" aria-hidden="true" /> running
            </span>
          </div>
          <div className="tl-body">
            <p>{current.reason}</p>
            <WhyThisTest
              testName={current.test_name}
              reason={current.reason}
              ranking={current.ranking}
              chosen={current.test_id}
            />
          </div>
        </li>
      )}
    </ol>
  );
}

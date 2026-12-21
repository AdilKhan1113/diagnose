import type { BeliefItem } from "../types";
import { pct } from "../state";

interface Props {
  belief: BeliefItem[];
  limit?: number;
  highlight?: string | null;
}

/** Horizontal probability bars. Every bar carries its number; the width only repeats it. */
export function BeliefBars({ belief, limit = 8, highlight = null }: Props) {
  const shown = belief.slice(0, limit);
  const hidden = belief.length - shown.length;
  return (
    <div className="bars" role="list" aria-label="Possible causes, most likely first">
      {shown.map((b) => (
        <div
          key={b.id}
          className={`bar-row${b.id === highlight ? " is-top" : ""}`}
          role="listitem"
          aria-label={`${b.name}: ${pct(b.p)}`}
        >
          <span className="bar-name">{b.name}</span>
          <span className="bar-track" aria-hidden="true">
            <span className="bar-fill" style={{ width: `${Math.max(b.p * 100, 0.6)}%` }} />
          </span>
          <span className="bar-value">{pct(b.p)}</span>
        </div>
      ))}
      {hidden > 0 && <p className="muted small">+{hidden} less likely causes</p>}
    </div>
  );
}

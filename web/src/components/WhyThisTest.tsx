import { useId, useState } from "react";
import type { CandidateView } from "../types";

interface Props {
  testName: string;
  reason: string;
  ranking: CandidateView[];
  chosen: string;
}

/**
 * "Why this test?": the information-gain numbers behind a choice. A button toggles it, so it works with a
 * keyboard, a mouse and touch alike; Escape closes it.
 */
export function WhyThisTest({ testName, reason, ranking, chosen }: Props) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <span className="why">
      <button
        type="button"
        className="link-button"
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => e.key === "Escape" && setOpen(false)}
      >
        Why this test?
      </button>
      {open && (
        <div id={id} role="region" aria-label={`Why ${testName} was chosen`} className="why-panel">
          <p>{reason}</p>
          <p className="muted small">
            Each candidate's expected information gain (how much uncertainty it should remove, in bits), divided
            by how long it takes. The highest score runs next.
          </p>
          <table>
            <thead>
              <tr>
                <th scope="col">Test</th>
                <th scope="col" className="num">Info gain</th>
                <th scope="col" className="num">Time</th>
                <th scope="col" className="num">Bits per second</th>
              </tr>
            </thead>
            <tbody>
              {ranking.map((c) => (
                <tr key={c.test_id} className={c.test_id === chosen ? "is-chosen" : undefined}>
                  <td>
                    {c.name}
                    {c.test_id === chosen && <span className="visually-hidden"> (chosen)</span>}
                  </td>
                  <td className="num">{c.ig.toFixed(2)}</td>
                  <td className="num">{c.cost.toFixed(1)} s</td>
                  <td className="num">{c.score.toFixed(2)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </span>
  );
}

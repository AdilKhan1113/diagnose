import { useEffect, useReducer, useRef, useState } from "react";
import { fetchMeta, startSession, subscribe } from "./api";
import { BeliefBars } from "./components/BeliefBars";
import { ScenarioPicker } from "./components/ScenarioPicker";
import { Timeline } from "./components/Timeline";
import { VerdictCard } from "./components/VerdictCard";
import { initialState, pct, reducer } from "./state";
import type { Meta } from "./types";

type Mode = "demo" | "live";

/** The desktop app opens on "This computer" (?mode=live); the web page starts on the safe demo. */
function initialMode(): Mode {
  return new URLSearchParams(window.location.search).get("mode") === "live" ? "live" : "demo";
}

export function App() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [metaError, setMetaError] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>(initialMode);
  const [scenario, setScenario] = useState<string | null>(null);
  const [target, setTarget] = useState("");
  const [allowSlow, setAllowSlow] = useState(false);
  const [state, dispatch] = useReducer(reducer, initialState);
  const unsubscribe = useRef<(() => void) | null>(null);

  useEffect(() => {
    fetchMeta()
      .then((m) => {
        setMeta(m);
        setScenario(m.scenarios.find((s) => s.id === "hotel_wifi")?.id ?? m.scenarios[0]?.id ?? null);
      })
      .catch((e: Error) => setMetaError(e.message));
    return () => unsubscribe.current?.();
  }, []);

  const running = state.status === "running";

  // Bring the live results into view when a run starts, and the verdict when it's done (instantly if the user
  // prefers reduced motion).
  useEffect(() => {
    const target = { running: "run-title", done: "verdict-title" }[state.status as "running" | "done"];
    if (!target) return;
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    document.getElementById(target)?.scrollIntoView?.({ behavior: reduce ? "auto" : "smooth", block: "start" });
  }, [state.status, state.sessionId]);

  async function start() {
    unsubscribe.current?.();
    try {
      const id = await startSession({
        mode,
        scenario: mode === "demo" ? (scenario ?? undefined) : undefined,
        target: target.trim() || undefined,
        allow_slow: allowSlow,
      });
      dispatch({ type: "start", sessionId: id });
      unsubscribe.current = subscribe(
        id,
        (event) => dispatch({ type: "event", event }),
        (message) => dispatch({ type: "fail", message }),
      );
    } catch (e) {
      dispatch({ type: "fail", message: (e as Error).message });
    }
  }

  const chosenScenario = meta?.scenarios.find((s) => s.id === scenario) ?? null;
  const truthName =
    mode === "demo" && chosenScenario
      ? (meta?.hypotheses.find((h) => h.id === chosenScenario.truth)?.name ?? null)
      : null;
  const top = state.belief[0];
  const lastStep = state.steps[state.steps.length - 1];

  return (
    <div className="page">
      <header className="site-header">
        <h1>Diagnose</h1>
        <p className="muted">
          Why isn't the internet working? One test at a time, each chosen to tell the likely causes apart.
        </p>
      </header>

      <main>
        <section className="setup" aria-labelledby="setup-title">
          <h2 id="setup-title" className="visually-hidden">
            Set up a diagnosis
          </h2>
          <div className="mode" role="radiogroup" aria-label="What to diagnose">
            <label className={`mode-option${mode === "demo" ? " is-selected" : ""}`}>
              <input
                type="radio"
                name="mode"
                checked={mode === "demo"}
                onChange={() => setMode("demo")}
                disabled={running}
              />
              Demo <span className="muted small">(safe: no real tests)</span>
            </label>
            <label className={`mode-option${mode === "live" ? " is-selected" : ""}`}>
              <input
                type="radio"
                name="mode"
                checked={mode === "live"}
                onChange={() => setMode("live")}
                disabled={running}
              />
              This computer <span className="muted small">(read-only tests)</span>
            </label>
          </div>

          {metaError && <p role="alert">Can't reach the local Diagnose server: {metaError}</p>}
          {mode === "demo" && meta && (
            <ScenarioPicker
              scenarios={meta.scenarios}
              selected={scenario}
              onSelect={setScenario}
              disabled={running}
            />
          )}
          {mode === "live" && (
            <div className="live-options">
              <label>
                Is there a specific site that isn't working? <span className="muted small">(optional)</span>
                <input
                  type="text"
                  value={target}
                  placeholder="example.com"
                  onChange={(e) => setTarget(e.target.value)}
                  disabled={running}
                  autoComplete="off"
                />
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  checked={allowSlow}
                  onChange={(e) => setAllowSlow(e.target.checked)}
                  disabled={running}
                />{" "}
                Allow slow tests (traceroute, up to 20 s)
              </label>
              <p className="muted small">
                Diagnose only observes: it never changes a setting. It contacts only a few well-known public
                services, your router, and the site you name.
              </p>
            </div>
          )}
          <button
            type="button"
            className="primary start"
            onClick={start}
            disabled={running || (mode === "demo" && !scenario)}
          >
            {running ? "Diagnosing…" : state.status === "idle" ? "Start diagnosis" : "Run again"}
          </button>
        </section>

        {state.status !== "idle" && (
          <section className={`run${running ? " is-running" : ""}`} aria-labelledby="run-title">
            <h2 id="run-title">Most likely causes</h2>
            <BeliefBars belief={state.belief} highlight={top?.id ?? null} />
            <div className="visually-hidden" aria-live="polite">
              {lastStep &&
                `${lastStep.test_name}: ${lastStep.outcome}. Most likely now: ${top?.name}, ${pct(top?.p ?? 0)}.`}
            </div>
            <h2>Tests</h2>
            <Timeline steps={state.steps} current={state.current} />
            {state.status === "error" && <p role="alert">Something went wrong: {state.error}</p>}
          </section>
        )}

        {state.status === "done" && state.result && state.sessionId && (
          <VerdictCard result={state.result} sessionId={state.sessionId} truthName={truthName} />
        )}
      </main>

      <footer className="muted small">
        Diagnose {meta?.version ?? ""} runs on this computer. Nothing is uploaded.
      </footer>
    </div>
  );
}

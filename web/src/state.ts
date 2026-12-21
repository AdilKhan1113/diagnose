import type { BeliefItem, ChoseEvent, DiagnoseEvent, SessionResult, Step } from "./types";

export interface RunState {
  status: "idle" | "running" | "done" | "error";
  sessionId: string | null;
  belief: BeliefItem[];
  steps: Step[];
  current: ChoseEvent | null;
  result: SessionResult | null;
  error: string | null;
  elapsed: number;
}

export const initialState: RunState = {
  status: "idle",
  sessionId: null,
  belief: [],
  steps: [],
  current: null,
  result: null,
  error: null,
  elapsed: 0,
};

export type Action =
  | { type: "start"; sessionId: string }
  | { type: "event"; event: DiagnoseEvent }
  | { type: "fail"; message: string }
  | { type: "reset" };

export function reducer(state: RunState, action: Action): RunState {
  switch (action.type) {
    case "start":
      return { ...initialState, status: "running", sessionId: action.sessionId };
    case "fail":
      return { ...state, status: "error", error: action.message, current: null };
    case "reset":
      return initialState;
    case "event": {
      const ev = action.event;
      switch (ev.type) {
        case "started":
          return { ...state, belief: ev.hypotheses };
        case "chose":
          return { ...state, current: ev };
        case "observed":
          return { ...state, current: null, steps: [...state.steps, ev.step], belief: ev.belief, elapsed: ev.elapsed_s };
        case "finished":
          return { ...state, status: "done", current: null, result: ev.result, belief: ev.result.belief };
        case "error":
          return { ...state, status: "error", error: ev.message, current: null };
      }
    }
  }
  return state;
}

/** Outcomes that mean "this part works" get a tick, failures a cross, the rest a dot: never colour alone. */
export function outcomeTone(outcome: string): "good" | "bad" | "warn" | "neutral" {
  const good = ["ok", "up", "clean", "good", "strong", "dhcp_ok", "static_ok", "none", "beyond"];
  const bad = ["fail", "down", "bad", "tls_error", "skewed", "mismatch", "apipa", "disconnected", "local", "very_weak"];
  const warn = ["redirected", "weak", "degraded", "slow", "static_suspect", "proxy_set", "vpn_active", "isp"];
  if (good.includes(outcome)) return "good";
  if (bad.includes(outcome)) return "bad";
  if (warn.includes(outcome)) return "warn";
  return "neutral";
}

export function pct(p: number): string {
  if (p > 0 && p < 0.005) return "<1%";
  return `${Math.round(p * 100)}%`;
}

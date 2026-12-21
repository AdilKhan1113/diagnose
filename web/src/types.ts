// Mirrors the event and result models in diagnose/engine/session.py.

export interface BeliefItem {
  id: string;
  name: string;
  p: number;
}

export interface CandidateView {
  test_id: string;
  name: string;
  ig: number;
  cost: number;
  score: number;
}

export interface Shift {
  hypothesis: string;
  name: string;
  before: number;
  after: number;
  kind: "raised" | "lowered" | "ruled_out";
}

export interface Step {
  index: number;
  test_id: string;
  test_name: string;
  reason: string;
  ig: number;
  score: number;
  cost: number;
  separates: string[] | null;
  ranking: CandidateView[];
  outcome: string;
  duration: number;
  summary: string;
  raw: Record<string, unknown>;
  error: string | null;
  shift: Shift | null;
  belief_after: BeliefItem[];
}

export interface EvidenceItem {
  test_id: string;
  test_name: string;
  outcome: string;
  summary: string;
  ratio: number;
  supports: boolean;
}

export interface Verdict {
  hypothesis: string;
  name: string;
  headline: string;
  explanation: string;
  confidence: number;
  confident: boolean;
  stop_reason: "confident" | "no_informative_test" | "budget";
  message: string;
  top: BeliefItem[];
  evidence: EvidenceItem[];
  fixes: string[];
  technical: string[];
  owner_note: string | null;
  next_steps: string[];
  human_checks: string[];
}

export interface SessionResult {
  os_family: "windows" | "macos" | "linux";
  target: string | null;
  elapsed_s: number;
  steps: Step[];
  belief: BeliefItem[];
  verdict: Verdict;
  platform: Record<string, unknown>;
}

export interface StartedEvent {
  type: "started";
  hypotheses: BeliefItem[];
  target: string | null;
  os_family: string;
  tests_available: string[];
}

export interface ChoseEvent {
  type: "chose";
  index: number;
  test_id: string;
  test_name: string;
  reason: string;
  ig: number;
  score: number;
  cost: number;
  separates: string[] | null;
  ranking: CandidateView[];
}

export interface ObservedEvent {
  type: "observed";
  step: Step;
  belief: BeliefItem[];
  elapsed_s: number;
}

export interface FinishedEvent {
  type: "finished";
  result: SessionResult;
}

export interface ErrorEvent {
  type: "error";
  message: string;
}

export type DiagnoseEvent = StartedEvent | ChoseEvent | ObservedEvent | FinishedEvent | ErrorEvent;

export interface ScenarioMeta {
  id: string;
  title: string;
  story: string;
  truth: string;
  os: string;
}

export interface Meta {
  version: string;
  hypotheses: { id: string; name: string }[];
  tests: { id: string; name: string; cost: number; opt_in: boolean }[];
  scenarios: ScenarioMeta[];
}

export interface StartOptions {
  mode: "demo" | "live";
  scenario?: string;
  target?: string;
  allow_slow?: boolean;
  pace?: number;
}

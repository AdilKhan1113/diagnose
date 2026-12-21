import type { BeliefItem, ChoseEvent, SessionResult, Step } from "./types";

export const belief: BeliefItem[] = [
  { id: "captive_portal", name: "Network needs a sign-in page", p: 0.9 },
  { id: "no_fault", name: "No network fault found", p: 0.06 },
  { id: "upstream_down", name: "No internet beyond the router", p: 0.003 },
];

export const ranking = [
  { test_id: "captive_check", name: "Captive portal check", ig: 0.57, cost: 1.5, score: 0.38 },
  { test_id: "dns_system", name: "DNS lookup (system)", ig: 0.4, cost: 1.0, score: 0.4 },
];

export const chose: ChoseEvent = {
  type: "chose",
  index: 1,
  test_id: "captive_check",
  test_name: "Captive portal check",
  reason: "Checking Captive portal check next: it best separates “No network fault found” from “Network needs a sign-in page”.",
  ig: 0.57,
  score: 0.38,
  cost: 1.5,
  separates: ["no_fault", "captive_portal"],
  ranking,
};

export const step: Step = {
  index: 1,
  test_id: "captive_check",
  test_name: "Captive portal check",
  reason: chose.reason,
  ig: 0.57,
  score: 0.38,
  cost: 1.5,
  separates: ["no_fault", "captive_portal"],
  ranking,
  outcome: "redirected",
  duration: 0.5,
  summary: "Expected HTTP 204, got 302 redirect to http://login.example/portal",
  raw: {},
  error: null,
  shift: { hypothesis: "captive_portal", name: "Network needs a sign-in page", before: 0.13, after: 0.9, kind: "raised" },
  belief_after: belief,
};

export const result: SessionResult = {
  os_family: "windows",
  target: null,
  elapsed_s: 1.8,
  steps: [step],
  belief,
  platform: {},
  verdict: {
    hypothesis: "captive_portal",
    name: "Network needs a sign-in page",
    headline: "This network needs you to sign in. Open any web page and look for the login screen.",
    explanation: "",
    confidence: 0.9,
    confident: true,
    stop_reason: "confident",
    message: "",
    top: belief,
    evidence: [
      { test_id: "captive_check", test_name: "Captive portal check", outcome: "redirected", summary: "302", ratio: 51.2, supports: true },
    ],
    fixes: ["Open your web browser and go to http://neverssl.com."],
    technical: ["curl -sI http://connectivitycheck.gstatic.com/generate_204"],
    owner_note: "Ask the front desk.",
    next_steps: ["Sign in again if it expired."],
    human_checks: [],
  },
};

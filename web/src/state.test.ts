import { initialState, outcomeTone, pct, reducer } from "./state";
import { belief, chose, result, step } from "./fixtures";

describe("reducer", () => {
  it("follows a session from start to verdict", () => {
    let s = reducer(initialState, { type: "start", sessionId: "abc" });
    expect(s.status).toBe("running");
    s = reducer(s, { type: "event", event: { type: "started", hypotheses: belief, target: null, os_family: "windows", tests_available: [] } });
    expect(s.belief).toHaveLength(3);
    s = reducer(s, { type: "event", event: chose });
    expect(s.current?.test_id).toBe("captive_check");
    s = reducer(s, { type: "event", event: { type: "observed", step, belief, elapsed_s: 0.5 } });
    expect(s.current).toBeNull();
    expect(s.steps).toHaveLength(1);
    expect(s.elapsed).toBe(0.5);
    s = reducer(s, { type: "event", event: { type: "finished", result } });
    expect(s.status).toBe("done");
    expect(s.result?.verdict.hypothesis).toBe("captive_portal");
  });

  it("records errors and resets", () => {
    const s = reducer(initialState, { type: "event", event: { type: "error", message: "boom" } });
    expect(s.status).toBe("error");
    expect(reducer(s, { type: "fail", message: "x" }).error).toBe("x");
    expect(reducer(s, { type: "reset" })).toEqual(initialState);
  });
});

describe("helpers", () => {
  it("formats percentages without hiding tiny values", () => {
    expect(pct(0.904)).toBe("90%");
    expect(pct(0.001)).toBe("<1%");
    expect(pct(0)).toBe("0%");
  });
  it("gives every outcome a tone", () => {
    expect(outcomeTone("ok")).toBe("good");
    expect(outcomeTone("fail")).toBe("bad");
    expect(outcomeTone("redirected")).toBe("warn");
    expect(outcomeTone("inconclusive")).toBe("neutral");
  });
});

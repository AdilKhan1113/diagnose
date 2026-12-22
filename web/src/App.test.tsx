import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import { belief, chose, result, step } from "./fixtures";
import type { DiagnoseEvent } from "./types";

class FakeEventSource {
  static last: FakeEventSource | null = null;
  static CLOSED = 2;
  readyState = 1;
  onerror: (() => void) | null = null;
  listeners: Record<string, ((m: MessageEvent<string>) => void)[]> = {};
  constructor(public url: string) {
    FakeEventSource.last = this;
  }
  addEventListener(type: string, fn: (m: MessageEvent<string>) => void) {
    (this.listeners[type] ??= []).push(fn);
  }
  emit(data: DiagnoseEvent) {
    for (const fn of this.listeners[data.type] ?? []) fn({ data: JSON.stringify(data) } as MessageEvent<string>);
  }
  close() {
    this.readyState = 2;
  }
}

const meta = {
  version: "0.1.0",
  hypotheses: [{ id: "captive_portal", name: "Network needs a sign-in page" }],
  tests: [],
  scenarios: [
    { id: "hotel_wifi", title: "Hotel Wi-Fi", story: "You're in a hotel.", truth: "captive_portal", os: "windows" },
    { id: "isp_outage", title: "Internet provider outage", story: "Call drops.", truth: "upstream_down", os: "macos" },
  ],
};

describe("App", () => {
  beforeEach(() => {
    vi.stubGlobal("EventSource", FakeEventSource);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url === "/api/meta") return new Response(JSON.stringify(meta));
        if (url === "/api/sessions" && init?.method === "POST") {
          expect(JSON.parse(String(init.body))).toMatchObject({ mode: "demo", scenario: "hotel_wifi" });
          return new Response(JSON.stringify({ id: "s1" }), { status: 201 });
        }
        return new Response("not found", { status: 404 });
      }),
    );
  });
  afterEach(() => vi.unstubAllGlobals());

  it("runs a demo scenario from picker to verdict", async () => {
    const user = userEvent.setup();
    render(<App />);
    const hotel = await screen.findByRole("radio", { name: /Hotel Wi-Fi/ });
    expect(hotel).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Start diagnosis" }));
    await waitFor(() => expect(FakeEventSource.last?.url).toBe("/api/sessions/s1/events"));
    const es = FakeEventSource.last!;
    act(() => es.emit({ type: "started", hypotheses: belief, target: null, os_family: "windows", tests_available: [] }));
    act(() => es.emit(chose));
    expect(screen.getByRole("button", { name: "Diagnosing…" })).toBeDisabled();
    expect(screen.getByText("running")).toBeInTheDocument();
    act(() => es.emit({ type: "observed", step, belief, elapsed_s: 0.5 }));
    act(() => es.emit({ type: "finished", result }));
    expect(await screen.findByText(/This network needs you to sign in/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run again" })).toBeEnabled();
    expect(es.readyState).toBe(2);
  });

  it("opens on this computer when the desktop app asks for it", async () => {
    window.history.replaceState(null, "", "/?mode=live");
    render(<App />);
    expect(await screen.findByRole("radio", { name: /This computer/ })).toBeChecked();
    window.history.replaceState(null, "", "/");
  });

  it("switches to live mode with a site field and the read-only promise", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("radio", { name: /Hotel Wi-Fi/ });
    await user.click(screen.getByRole("radio", { name: /This computer/ }));
    expect(screen.getByRole("textbox", { name: /specific site/ })).toBeInTheDocument();
    expect(screen.getByText(/never changes a setting/)).toBeInTheDocument();
  });
});

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { BeliefBars } from "./BeliefBars";
import { Timeline } from "./Timeline";
import { VerdictCard } from "./VerdictCard";
import { WhyThisTest } from "./WhyThisTest";
import { belief, chose, ranking, result, step } from "../fixtures";

describe("BeliefBars", () => {
  it("shows the number on every bar (never colour or width alone)", () => {
    render(<BeliefBars belief={belief} limit={2} />);
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveAccessibleName("Network needs a sign-in page: 90%");
    expect(screen.getByText("90%")).toBeInTheDocument();
    expect(screen.getByText("+1 less likely causes")).toBeInTheDocument();
  });
});

describe("WhyThisTest", () => {
  it("opens with the keyboard and shows the information-gain numbers", async () => {
    const user = userEvent.setup();
    render(<WhyThisTest testName="Captive portal check" reason={chose.reason} ranking={ranking} chosen="captive_check" />);
    const button = screen.getByRole("button", { name: "Why this test?" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    button.focus();
    await user.keyboard("{Enter}");
    expect(button).toHaveAttribute("aria-expanded", "true");
    const panel = screen.getByRole("region", { name: "Why Captive portal check was chosen" });
    expect(panel).toHaveTextContent("0.57");
    expect(panel).toHaveTextContent("1.5 s");
    expect(panel).toHaveTextContent("(chosen)");
    await user.keyboard("{Escape}");
    expect(button).toHaveAttribute("aria-expanded", "false");
  });
});

describe("Timeline", () => {
  it("lists results with text labels and the running test", () => {
    render(<Timeline steps={[step]} current={{ ...chose, index: 2, test_id: "https_check", test_name: "Secure connection (HTTPS)" }} />);
    expect(screen.getByText("redirected")).toBeInTheDocument();
    expect(screen.getByText(/raised “Network needs a sign-in page” \(13% → 90%\)/)).toBeInTheDocument();
    expect(screen.getByText("running")).toBeInTheDocument();
  });
  it("renders nothing before the first test", () => {
    const { container } = render(<Timeline steps={[]} current={null} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe("VerdictCard", () => {
  it("copies the redacted ticket report", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const fetchMock = vi.fn().mockResolvedValue(new Response("# Network diagnosis report"));
    vi.stubGlobal("fetch", fetchMock);
    render(<VerdictCard result={result} sessionId="abc" truthName="Network needs a sign-in page" />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("This network needs you to sign in");
    expect(screen.getByText(/correct\./)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Copy ticket report" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("# Network diagnosis report"));
    expect(fetchMock.mock.calls[0][0]).toBe("/api/sessions/abc/report?format=md&redact=true");
    expect(screen.getByRole("status")).toHaveTextContent("Report copied");
    expect(screen.getByRole("link", { name: "Download HTML report" })).toHaveAttribute(
      "href",
      "/api/sessions/abc/report?format=html&redact=true",
    );
    vi.unstubAllGlobals();
  });

  it("copies during the click itself, without waiting for a download (Safari, macOS app)", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("# Ready before the click")));
    render(<VerdictCard result={result} sessionId="abc" />);
    await new Promise((r) => setTimeout(r, 20)); // the report is fetched as soon as the verdict shows
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    screen.getByRole("button", { name: "Copy ticket report" }).click();
    expect(writeText).toHaveBeenCalledWith("# Ready before the click"); // synchronously: no await in between
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Report copied"));
    vi.unstubAllGlobals();
  });

  it("shows the honest version when not confident", () => {
    const unsure = {
      ...result,
      verdict: { ...result.verdict, confident: false, message: "Diagnose couldn't be sure.", human_checks: ["Check the router lights."] },
    };
    render(<VerdictCard result={unsure} sessionId="abc" />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("Diagnose couldn't be sure.");
    expect(screen.getByText("Check the router lights.")).toBeInTheDocument();
    expect(screen.getByText(/Best guess \(not sure\)/)).toBeInTheDocument();
  });
});

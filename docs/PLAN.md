# Diagnose: build plan

This is the working plan written before any code. It covers the milestones, the risks I can see, and the places where I think the spec is wrong or needs a change. Each change is also recorded as a one-line entry in `DECISIONS.md`.

## Milestones

| # | Milestone | What "done" means | Main files |
|---|---|---|---|
| M1 | Engine and knowledge base | Golden and property tests pass. A scripted session on the fake backend reaches the right verdict. | `diagnose/engine/*`, `diagnose/knowledge/*`, `knowledge/*.yaml`, `diagnose/probes/fake.py` |
| M2 | Simulator | `diagnose simulate --cases N --seed S` prints the same comparison table every time for the same seed and writes `docs/RESULTS.md` with one chart. | `diagnose/sim/*` |
| M3 | Real probes and CLI | Windows, Linux and macOS probers. Every parser has fixture tests. A live `rich` CLI. Markdown, HTML and JSON reports with redaction. An endpoint allow-list enforced in code. | `diagnose/probes/*`, `diagnose/report/*`, `diagnose/cli.py` |
| M4 | Fault Lab | `make lab` builds a client, switch, router and "internet" topology, injects each fault, runs the real CLI inside it and writes the lab section of `RESULTS.md`. Likelihood changes are recorded in `DECISIONS.md`. | `lab/*` |
| M5 | Web UI and demo mode | FastAPI on 127.0.0.1 with server-sent events. React + TypeScript UI with a scenario picker, animated bars, "Why this test?" and a copyable report. vitest tests and one Playwright test. | `diagnose/api.py`, `web/*` |
| M6 | Polish | Locally learned priors (Dirichlet counts), packaging, README with GIF, MATH, ARCHITECTURE and INTERVIEW-NOTES, CI. | docs, `pyproject.toml`, `.github/` |

The test suite runs at every milestone boundary, followed by a commit. Main is never left red.

## Order of work inside M1

1. `engine/belief.py`: log-space belief, Bayes update with log-sum-exp.
2. `engine/infogain.py`: entropy, predictive distribution, expected information gain, cost-weighted score.
3. `engine/policy.py`: candidate filtering (already run, prerequisites, opt-in, budget), choice, the stopping rule and a "why this test" explanation.
4. `knowledge/` loaders: pydantic models, row-sum validation, the probability floor, cross-file consistency (every test has a row for every hypothesis, every prior has a hypothesis).
5. `engine/session.py`: a run with history, evidence ranking and an honest verdict.
6. `probes/fake.py`: a scenario-driven backend, so the engine can be exercised end to end with no network.
7. Tests: golden cases worked by hand in `docs/MATH.md` and checked to 1e-12. Property tests with `hypothesis`. An independent numpy implementation used as a cross-check.

## Risks

- **The likelihoods are my judgement, not measurements.** The simulator samples from those same tables, so it will flatter the model. Mitigation: say so in `RESULTS.md`, treat the Fault Lab as the real test, and record each lab-driven adjustment.
- **Conditional independence is false for some pairs.** `ping_public_ip` and `loss_latency` are related, and so are `captive_check`, `https_check` and `target_site`, because all of them need DNS and HTTP to work. Under independence, related tests double-count. Mitigation: define outcomes to reduce overlap (for example, `loss_latency` reports `inconclusive` when nothing replies at all), document the weakness, and let the IG policy skip them naturally. Once a hypothesis cluster is chosen, related tests add little information.
- **Parser fragility across OSes and languages.** Windows output is localised. Mitigation: prefer language-independent sources (PowerShell `ConvertTo-Json`, the numeric columns of `route print`, `TTL=` in ping replies), use text parsing only as a fallback, and return `inconclusive` when text can't be read.
- **Fixture provenance.** I can capture real Linux output in this sandbox. I cannot run Windows or macOS here, so those fixtures are reconstructed from the documented output formats and marked as such in `tests/fixtures/README.md`. A `diagnose capture-fixtures` command lets the owner record real ones on their own machines.
- **CI runners have unusual networks.** GitHub-hosted runners block outbound ICMP. The M3 acceptance criterion is "completes and writes a valid report", not "gets the right verdict on a runner". The model treats "ICMP blocked but HTTPS fine" as a realistic `no_fault` pattern, so a blocked ping should not dominate the result.
- **I cannot run GitHub Actions from this sandbox.** The workflow is written to be correct, but the Windows and macOS jobs stay unverified until the repository is pushed.
- **Scope.** Fifteen hypotheses × fifteen tests is 225 likelihood rows, each with a reason. That is the core knowledge of the project, so it gets real time and isn't generated mechanically.

## Where I think the spec needs to change

1. **Every test gets an `inconclusive` outcome.** The test table lists outcome sets without it for some tests (for example `link_status: up / down`), but Section 2.2 requires it for every test. I follow the rule.
2. **`wifi_signal` gains a `disconnected` outcome.** Without it, "Wi-Fi radio on but not joined to any network" has nowhere to go. That is the main signature of `wifi_disconnected`, and the outcome that separates it from `adapter_down`.
3. **`loss_latency` reports `inconclusive` when no reply arrives at all.** "100% loss" is not a measurement of link quality. It duplicates `ping_public_ip = fail`, and the independence assumption would count it twice.
4. **`site_down` only exists when the user names a site.** By definition it means "the site the user named is down". With no site named, the hypothesis is removed from the session (its prior goes to zero) rather than floored. The simulator mirrors this by naming a site in a fixed share of cases.
5. **The Fault Lab uses Linux network namespaces, not Docker.** There is no Docker daemon in this environment, and namespaces give the same isolation for this purpose with less to install. GitHub's Ubuntu runners support both, and namespaces need only `iproute2`, `iptables` and `dnsmasq`. The topology is client → switch (bridge) → router → upstream. The switch matters: without it, stopping the router's interface drops the client's carrier, and that looks like `adapter_down`, not `gateway_down`.
6. **`tc netem` is unavailable in this sandbox's kernel.** The congestion scenario tries `netem` first (it works on GitHub runners). Otherwise it falls back to random drops with iptables plus a small user-space ICMP echo responder that delays its replies. Both produce real loss and latency as seen by the real `ping`.
7. **Clock skew in the lab shifts the client's clock back by two days with libfaketime,** and the lab's TLS certificate is issued with `notBefore = now − 1h`. A two-day skew would not break TLS against a certificate issued months ago. Failures in the field usually come from larger skews (a dead CMOS battery resetting the clock to 2009) or from freshly renewed certificates. The lab reproduces the second case and the docs say so.
8. **`clock_check` reads the `Date` header over plain HTTP.** An HTTPS request fails for exactly the clock-skew case we're trying to detect.
9. **"Pure Python" engine.** The engine uses only `math` and the standard library. numpy is used in the simulator (seeded RNG and aggregation) and as an independent implementation that the tests compare against.
10. **The demo story's numbers are illustrative.** "4 tests", "13 tests" and "94%" in Section 11 are the shape we're aiming for. The real numbers come from the engine and the knowledge base, and the README quotes whatever they turn out to be. The checklist strategy runs 14 tests (15 when a site is named, plus `traceroute_locate` only if slow tests are allowed).
11. **Time budget.** Besides stopping when the budget is spent, tests whose expected cost exceeds the remaining budget are skipped. That is the same rule applied one step earlier.
12. **Costs are fixed per test.** In reality failures are slower than successes, because timeouts dominate. The engine uses expected cost as specified. Real durations are measured and reported in the Fault Lab. A belief-weighted expected cost is noted as future work.

## Interfaces fixed early, so milestones don't collide

- `ProbeResult(test_id, outcome, raw, duration, error)`: every prober, real or fake, returns this.
- `Prober.run(test_id, ctx) -> ProbeResult` and `Prober.platform_info() -> dict`.
- `Session.run()` yields typed events (`started`, `chose`, `observed`, `finished`). The CLI, the API's event stream and the simulator all consume the same events.
- The knowledge base is loaded once into an immutable `KnowledgeBase`. The engine never reads YAML.

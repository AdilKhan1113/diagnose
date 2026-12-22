# Architecture

Diagnose is a probabilistic reasoning engine fed by read-only network probes. Everything else (CLI, web UI, reports, simulator, Fault Lab) is a consumer of one event stream.

```
                    knowledge/*.yaml  (causes, tests, likelihoods, priors: data, not code)
                            │  loaded and validated once
                            ▼
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ engine                                                                      │
 │   belief.py   log-space posterior, Bayes update                             │
 │   infogain.py entropy, P(o), expected information gain, IG / cost^λ          │
 │   policy.py   allowed tests, next-test choice, stopping rule, "why"         │
 │   session.py  the loop: choose → probe → update → … → verdict + evidence   │
 └─────────────┬───────────────────────────────────────────────▲──────────────┘
               │ run(test_id)                                   │ ProbeResult
               ▼                                                │ (outcome, raw, duration)
 ┌────────────────────────────────────────────────────────────────────────────┐
 │ probes                                                                      │
 │   system.py   every test written once against OS hooks                      │
 │   windows.py / linux.py / macos.py   the hooks (commands → parsers)          │
 │   parsers/    pure functions: command text → data; classify.py → outcomes   │
 │   netguard.py allow-list Guard, bounded DNS, shell-free run_command          │
 │   fake.py     scenario replay (demo, simulator, tests)                      │
 └────────────────────────────────────────────────────────────────────────────┘
               session.events(): started → (chose → observed)* → finished
        ┌──────────────┬───────────────┬────────────────┬────────────────┐
        ▼              ▼               ▼                ▼                ▼
   cli.py + rich   api.py (SSE)    report/          sim/             lab/run_lab.py
   live terminal   → web/ (React)  md, html, json   strategies,      real faults in
   view                            + redaction      metrics          namespaces
```

## Engine

The engine knows nothing about networks. It sees hypothesis ids, tests with outcomes and costs, and a likelihood table per test. That makes it small (about 600 lines across four modules), pure, and easy to test. The maths modules use only the standard library, and tests compare them with an independent numpy implementation.

- **`Belief`** is immutable and stores normalised log-probabilities. An update returns a new `Belief`, so nothing can change a belief behind the session's back.
- **`policy.choose_next`** returns either a choice or a stop reason, never both and never neither. That invariant keeps the session loop to a few lines.
- **`Session.events()`** is a generator of typed pydantic events. `run()` just drains it. The CLI renders the events, the API streams them as server-sent events, and the simulator and lab read the final result. One stream for every consumer means a demo and a real run can't diverge.

## Knowledge base

Causes, tests, likelihoods and priors live in `knowledge/*.yaml`, not in code. The reasons:

- **Reviewable.** Every likelihood row has a one-line comment with its reasoning. A network engineer can review and argue with the model without reading Python.
- **Validated.** The loader rejects unknown fields, rows that don't sum to 1, rows naming the wrong outcomes, missing hypotheses, priors without causes, and unknown prerequisites. A typo can't silently become a probability.
- **Tunable from evidence.** Fault Lab findings change YAML, not code, and every change is logged with its reason in `DECISIONS.md`.
- **OS-aware where it matters.** `os_likelihoods` replaces individual rows per operating system. For example, a DHCP failure leaves no address on Linux but a 169.254.x.x address on Windows. Sessions use their OS's table.

The 0.01 floor is applied at load time, so the engine never sees an exact 0 or 1 (see MATH.md).

## Probes

Each test is implemented once, in `system.py`, against a handful of OS hooks: list adapters, find the default route, read Wi-Fi details and proxy settings, ping, traceroute. The OS classes implement only those hooks. Outcomes are decided by `parsers/classify.py`, the same rules on every OS, with thresholds as named constants.

Parsers are pure functions from text to data, so every one is tested against recorded output in `tests/fixtures/`. Where an OS offers a language-independent source, it is preferred over translated text: PowerShell `ConvertTo-Json` on Windows, `ip -j` JSON on Linux, `system_profiler -json` on macOS. The text fallbacks (`ipconfig /all`, `route print`) match labels in several languages and fall back to `inconclusive` when they can't read the output.

### Safety, in layers

1. **No shell.** `run_command` takes a fixed argument list, resolves the executable with `shutil.which`, and never uses `shell=True`. A static test walks the AST of every module to enforce this, and another checks that every command literal is a known read-only tool with no modifying sub-command.
2. **Allow-list.** Every HTTP request and DNS query goes through `Guard`, which refuses any destination not listed in `config/endpoints.yaml`, apart from the user's own (private) gateway and the site they named. A test records every destination a full run contacts and compares it with the allow-list.
3. **No admin.** Nothing needs elevation. Where an OS refuses (Windows Wi-Fi details without Location permission), the test reports `inconclusive`.
4. **Nothing changes.** Fixes are instructions for the user. Fix text is checked by a test so it never says to disable a firewall or antivirus, or to install software.
5. **Localhost only.** The web API binds to 127.0.0.1. It checks the Host header (against DNS rebinding) and the Origin header (against cross-site requests), requires JSON for state-changing requests, and sends no CORS headers.

## The fake backend: why everything is testable

`FakeProber` implements the same `Prober` protocol as the real probers, replaying outcomes from a scenario file. Unlisted tests get the most likely outcome for the scenario's true cause, so a scenario can't contradict the knowledge base by accident. The same class powers:

- **demo mode** (CLI `--demo`, and the web UI's scenario picker), with pacing so the bars visibly move;
- **the simulator**, where every sampled case becomes a scenario and runs through the real `Session`, so the simulator measures the shipped code rather than a copy of it;
- **the tests**, including the Playwright test that drives the web UI to a verdict.

## Reports and redaction

`report/` turns a `SessionResult` into Markdown (paste into a ticket), self-contained HTML (attach or print; light and dark) or JSON (round-trips). Redaction replaces IPv4 addresses with stable, class-preserving tokens (`[private-IP-1]`, `[APIPA-IP-1]`, `[public-IP-1]`), and MACs, IPv6 addresses, the hostname and Wi-Fi names with tokens too. A redacted report still reads correctly: "gateway [private-IP-2] doesn't answer". Well-known endpoint IPs (1.1.1.1) are not personal data and stay readable.

## Simulator and Fault Lab

The **simulator** (`sim/`) samples cases from the model (with an OS mix and optional extra noise) and runs four strategies on identical cases. It measures the strategy assuming the model is right, which flatters the model, and RESULTS.md says so.

The **Fault Lab** (`lab/`) builds client, switch, router and "internet" namespaces, injects one real fault per scenario, and runs the real CLI inside the client. It is the honest test: no outcome in it comes from the model. See `lab/README.md`.

## Repository map

| Path | What |
|---|---|
| `diagnose/engine/` | belief, information gain, policy, session |
| `diagnose/knowledge/` | YAML schema and loader |
| `diagnose/probes/` | probers, parsers, guard, fake backend, fixture capture |
| `diagnose/report/` | Markdown, HTML, JSON, redaction |
| `diagnose/sim/` | cases, strategies, metrics, RESULTS.md section and chart |
| `diagnose/api.py`, `web/` | local web API (SSE) and React UI |
| `diagnose/desktop.py`, `packaging/` | the desktop app: the web UI in a native window, with its own private server; PyInstaller recipe |
| `diagnose/cli.py`, `cli_view.py` | command line and live terminal view |
| `diagnose/priors_store.py` | learned priors from confirmed diagnoses (local only) |
| `knowledge/`, `config/` | the model and the endpoint allow-list |
| `lab/` | Fault Lab topology, services, scenarios, runner |
| `tests/` | unit, property, golden, parser-fixture, safety, API and CLI tests |

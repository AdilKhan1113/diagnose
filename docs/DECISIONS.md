# Decisions

One line per decision: what was decided and why. Newest at the bottom of each section.

## Spec changes (reasoning in PLAN.md)

- Every test has an `inconclusive` outcome, including those whose spec table omits it: Section 2.2 requires it, and a missing tool must never crash a run.
- `wifi_signal` gains a `disconnected` outcome: it is the main signature of `wifi_disconnected` and separates it from `adapter_down`.
- `loss_latency` returns `inconclusive` when nothing replies: 100% loss is "no path" (already measured by `ping_public_ip`), not a quality reading, and counting it twice under the independence assumption overstates the evidence.
- `site_down` is removed from the session (not floored) when no site is named: by definition it needs a named site.
- Fault Lab uses Linux network namespaces instead of Docker: no Docker daemon here; namespaces need only iproute2, iptables and dnsmasq, and work on GitHub's Ubuntu runners.
- Congestion in the lab falls back to iptables random loss plus a delaying user-space ICMP responder when `tc netem` is missing (it is missing from this sandbox's kernel).
- Lab clock skew moves the client clock back by two days with libfaketime, against a lab certificate issued one hour ago, so TLS fails as it would with a freshly renewed certificate.
- `clock_check` reads the Date header over plain HTTP, because HTTPS fails exactly when the clock is wrong.
- The engine maths uses only the standard library. numpy is used in the simulator and as an independent reference implementation in tests.
- Tests whose cost exceeds the remaining budget are skipped: the budget rule applied one step earlier.

## Engineering choices

- Python 3.12 via `uv`; hatchling build; `knowledge/` and `config/` are force-included in the wheel under `diagnose/_data/`, so `pipx install` works without a checkout.
- Ruff line length is 110, not 100: the knowledge comments and docstrings read better unwrapped, and 110 still fits side-by-side diffs.
- Ruff S311 (non-cryptographic random) is ignored globally: randomness is only used for simulation and sampling.
- The engine's core types (`Belief`, `TestModel`, `Model`) are frozen dataclasses, so a belief can't be changed by accident; every update returns a new object.
- Sessions emit typed events (`started`, `chose`, `observed`, `finished`). The CLI, the web API and the simulator all consume the same stream.
- Evidence in the verdict is ranked by the likelihood ratio P(o | verdict) / P(o | not verdict), with the alternatives weighted by their prior. It's simple to explain and is exactly the factor by which that result moved the odds.
- "Why this test?" names the pair of plausible causes the test separates best, weighted by P(a)·P(b)·TV distance between their outcome rows. It is used only for explanation, never for choosing.
- Cause names inside sentences are wrapped in typographic quotes, because names like "No address from DHCP" read badly mid-sentence.
- Demo scenarios pin only the results that tell the story. Unpinned tests return the most likely outcome for the true cause, so a scenario file can't contradict the knowledge base by accident.
- `subnet_sanity` costs the same as `ip_config` (0.8 s): it needs the same adapter data.

## Likelihood changes

- (M1, scripted demo session) `dns_direct`: `dns_failure` row `ok` 0.07 → 0.03 and `dns_misconfigured` row `ok` 0.92 → 0.94. `dns_direct` is the only test that separates the two causes, and by definition `dns_failure` means public resolvers fail too. With the softer values, the most typical misconfigured-DNS observations could never pass 89%.
- (M1) `dns_misconfigured` fix steps gain "restart the router if DNS was already automatic": a hung router DNS proxy, with public DNS still working through NAT, matches this hypothesis's evidence exactly, but the "set DNS to automatic" fix doesn't help in that case.

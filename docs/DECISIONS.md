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

- (M3) Windows probes read one PowerShell `ConvertTo-Json` snapshot (Get-NetAdapter, Get-NetIPAddress, Get-NetRoute, Get-DnsClientServerAddress), because it is identical in every display language. `ipconfig /all` and `route print` are the fallback when PowerShell is blocked.
- (M3) Windows `ping` can't send faster than one echo per second without admin rights, so `loss_latency` runs four 5-echo pings in parallel (20 echoes in about 5 s) and merges them.
- (M3) Windows ping replies count only if the line contains `TTL=`, which is never translated. "Destination host unreachable" replies, which Windows counts as received, are not successes.
- (M3) "<1 ms" round trips are read as 1 ms: an upper bound, and the difference never changes an outcome.
- (M3) Wi-Fi "strong" means −70 dBm or better (60% on Windows' linear scale, where dBm = percent/2 − 100). The tests.yaml description was updated to match.
- (M3) A default gateway is only added to the allow-list when it is a private (RFC 1918, CGNAT or link-local) address. A "gateway" on a public address is not the user's LAN.
- (M3) The site the user names is validated (http/https with a hostname) when the session starts, so the CLI and API reject bad input before any test runs.
- (M3) The local API was built in M3 alongside `diagnose serve`. M5 adds only the React UI and its tests.
- (M3) Redaction replaces IPs with stable, class-preserving pseudonyms ([private-IP-1], [APIPA-IP-1], [public-IP-1]). A redacted report can still say "gateway [private-IP-2] doesn't answer", and APIPA stays recognisable. Well-known endpoint IPs stay readable.
- (M3) Hostname and SSID redaction matches whole words only, so a host called "PC" doesn't mangle "PCIe".
- (M3) Ruff's E501 is disabled: `ruff format` enforces line length, and the long literals it can't wrap (URLs, fixture text, CSS) are allowed.
- (M3) Linux fixtures are real captures where possible. Windows and macOS fixtures are reconstructed from documented formats, and `diagnose capture-fixtures` exists to replace them with real captures (tests/fixtures/README.md).
- (M4) HTTP probes resolve their host first, with a hard timeout, and reuse a failed lookup for 20 s. httpx's timeouts don't cover the OS resolver, which blocks for 10 s or more per name when DNS is dead. Skipped when a proxy handles the request, because the proxy resolves the name.
- (M4) The lab client's DHCP script adds the address with `valid_lft` = lease time, so `ip -j addr` marks it `dynamic`, as NetworkManager and systemd-networkd do. That's how the Linux probe tells DHCP from static.
- (M4) The lab's web servers skip Python `HTTPServer`'s reverse-DNS lookup of their own address. Inside a namespace it stalls for seconds before the socket starts listening.
- (M4) Each lab scenario gets a fresh topology, so no scenario can leak state into the next.
- (M4) The checklist baseline in the lab is one extra run of every test on the same broken network, using a hidden `--run-all` flag. The decision tree reads that run's outcomes, so all three strategies see the same evidence.
- (M4, bug fix) The stopping rule now matches the spec: stop when *no* remaining test has IG ≥ 0.05 bits. Previously it stopped when the best-*scoring* test was below 0.05, even if a slower test was still informative. Tests below 0.05 bits are also never chosen, however cheap they are. Found when the weak-Wi-Fi demo stopped at 89% with `loss_latency` still worth running.
- (M4) Likelihoods can differ by OS (`os_likelihoods` in tests.yaml). Sessions use their OS's table, and the simulator samples machines as 70% Windows, 20% macOS, 10% Linux. See the likelihood changes below for why.
- (M5) `wifi_signal` has a `very_weak` outcome (below −80 dBm). −72 dBm is marginal, while −88 dBm is unusable, and lumping them together threw away the evidence that separates weak Wi-Fi from congestion.
- (M5) Demo scenarios can declare `expect_confident: false`. "Airplane mode" shows Diagnose stopping honestly at 85%, because "Wi-Fi joined to nothing, no cable link" can't say whether the machine normally uses Wi-Fi or a cable. A technician would have to ask.
- (M5) Demo pacing waits 0.6–1.2 s per test, so the bars can be followed, never the real timeout lengths.
- (M5) The web UI defaults to demo mode. Live mode runs the same read-only probes as the CLI, and its text says so.
- (CI, bug fix) The CLI always writes UTF-8, even when redirected. Windows gives pipes the legacy code page (cp1252), so `diagnose run > log.txt` crashed on the first arrow and piped `--json` wasn't valid UTF-8. The first Windows CI run exposed it. A test now forces cp1252 on every OS, and a static check requires `encoding=` on every text file read and write.
- (CI, bug fix) Behind a full-tunnel VPN, the local-network tests read the Wi-Fi or Ethernet adapter underneath, not the tunnel. Before, a healthy laptop on a work VPN was read as "static address with a problem" and "not on Wi-Fi". A default route with no router address makes `ping_gateway` inconclusive, not failed.
- (CI, bug fix) The adapter that carries the default route counts as a link even if it looks virtual. On a virtual machine it's the hypervisor's network card, and `link_status` would otherwise say "down".
- (CI, bug fix) A macOS `utun` interface counts as a VPN only if it has an IPv4 address. macOS always keeps a few of its own, so every Mac would have looked like a VPN user.
- (CI) The real-run job also runs every probe once on Windows, macOS and Linux and checks the facts any runner must show (`scripts/check_report.py`). The three bugs above came from reading the first real reports; reconstructed fixtures couldn't show them.
- (CI, bug fix) Each lab dnsmasq has its own pid file. Two are started together in different network namespaces, but namespaces don't separate the filesystem, so they raced for `/var/run/dnsmasq.pid` and one died in 7 of 60 paired starts (0 of 60 with separate files). A lab wait that times out now prints the service logs, which is how this was found.
- (CI, bug fix) Linux `ping` runs without `-w`. With a deadline, iputils keeps sending until it has N *replies*, so a dead path got 10 pings instead of 3.
- (CI, bug fix) On Linux, an address counts as DHCP if it's `dynamic` *or* its default route has `protocol dhcp`. A lease that never expires (common on cloud machines) has no `dynamic` flag.
- (first real laptop run) Linux takes the median of five Wi-Fi readings over 0.8 s. Two runs in a row on a laptop near -70 dBm said "strong", then "weak", because a single instant reading jumps by several dB. Windows and macOS stay at one reading, because their tools are too slow to repeat.
- (first real laptop run) An unsure verdict also shows the strongest result *against* it, since that's what kept it unsure. A healthy-but-unsure result says the connection looks healthy instead of calling "No network fault found" a cause, and the CLI no longer asks whether a fix worked when there was nothing to fix.
- (desktop app) The Windows and Mac apps show the existing web UI in a native window with pywebview, using the engine the system already has (Edge WebView2, WebKit). One UI to maintain, and no bundled browser as with Electron. The server listens on a free 127.0.0.1 port and stops with the window; without a usable window, the page opens in the browser.
- (desktop app) The packaged apps have a `--self-test`: open the window, run the Hotel Wi-Fi demo by clicking, then a real diagnosis. CI runs it on each built app, because an app that builds can still fail to start.
- (desktop app) Commands run with `CREATE_NO_WINDOW` on Windows. A windowed app has no console, so every `ping` would otherwise flash one up.
- (desktop app) The ticket report is fetched as soon as the verdict shows, not on the click. WebKit (Safari and the Mac app) only allows copying during the click itself.
- (desktop app) The apps aren't signed: Apple and Microsoft certificates cost money every year. Users see a warning the first time, and the release notes say how to continue.
- (first real MacBook run) Tests can have a different cost on one system (`os_cost`). Reading the Wi-Fi signal took 4.7 s on a MacBook, where `system_profiler` is slow, but the policy assumed 1 s and ran it early. With the measured cost, a replay of that run takes 4.0 s instead of 8.7 s and ends at 93% instead of 95%, still above the 90% threshold. No verdict changed in the 12 demo scenarios. This rests on one Mac, so the value may need adjusting.

## Likelihood changes

- (M1, scripted demo session) `dns_direct`: `dns_failure` row `ok` 0.07 → 0.03 and `dns_misconfigured` row `ok` 0.92 → 0.94. `dns_direct` is the only test that separates the two causes, and by definition `dns_failure` means public resolvers fail too. With the softer values, the most typical misconfigured-DNS observations could never pass 89%.
- (M1) `dns_misconfigured` fix steps gain "restart the router if DNS was already automatic": a hung router DNS proxy, with public DNS still working through NAT, matches this hypothesis's evidence exactly, but the "set DNS to automatic" fix doesn't help in that case.
- (M4, Fault Lab) OS-specific `ip_config` rows. The lab showed that a DHCP failure on Linux leaves *no* address, while Windows and macOS self-assign 169.254.x.x. The population row (58% APIPA, 34% none) was right on average but wrong for every individual OS. Overrides: Windows 86% APIPA, macOS 82% APIPA, Linux 79% no address. Windows also drops even static addresses on a disconnected adapter, and Linux keeps them.
- (M4, Fault Lab) OS-specific `bad_static_config` rows. Linux refuses a default route to a gateway outside the subnet, so a wrong static subnet shows "static address, no gateway" (`static_suspect`, subnet `inconclusive`). Windows installs the route, so the mismatch is visible. Before this, the Linux lab case stopped at 55%.
- (M4, Fault Lab) `ip_config` / `dhcp_failure`: `static_suspect` 0.02 → 0.01. A DHCP failure never produces a manual address; this is only the misread rate.
- (M4, Fault Lab) `subnet_sanity` / `bad_static_config`: `inconclusive` 0.15 → 0.25 (base). With no gateway configured there is nothing to compare, and that is one of the commonest bad-static cases.
- (M4) `link_status` / `adapter_down`: `up` 0.06 → 0.03. Virtual and VPN adapters are excluded from the link check, so "up" under this cause needs a misread.
- (M5, demo scenarios) `wifi_signal` / `adapter_down`: `disconnected` 0.30 → 0.18, `not_wifi` 0.56 → 0.68. Unplugged cables and disabled adapters mostly happen on wired desks with no Wi-Fi in use. An idle Wi-Fi radio beside an unplugged cable is the less common case.
- (M5, demo scenarios) `wifi_signal` / `congestion`: weak-signal rate 0.12 → 0.07 (back to the population rate). A saturated link or busy airtime doesn't lower RSSI, so a weak reading during congestion is a coincidence.
- Not changed, on purpose: `P(loss_latency = bad | no_fault)` stays at 0.02, even though the lab's congestion case usually ends at 88%, just under the threshold (both with the sandbox's substitute and with real `tc netem` on GitHub). The verdict is right and is reported as "not sure". Pushing the value to the floor just to clear 90% would make the model overconfident about real users' bad moments.


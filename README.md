# Diagnose

**"My internet isn't working. Why?"**, answered the way a good technician works: one test at a time, each chosen because it best separates the likely causes, with Bayes' theorem keeping score.

[![CI](https://github.com/AdilKhan1113/diagnose/actions/workflows/ci.yml/badge.svg)](https://github.com/AdilKhan1113/diagnose/actions/workflows/ci.yml)
[![Fault Lab](https://github.com/AdilKhan1113/diagnose/actions/workflows/lab.yml/badge.svg)](https://github.com/AdilKhan1113/diagnose/actions/workflows/lab.yml)

![Demo: Hotel Wi-Fi. Diagnose checks the address, the clock, then the captive-portal check, which comes back redirected; "Network needs a sign-in page" jumps to 90% and the verdict tells the user to open a web page and sign in.](docs/img/demo.gif)

Diagnose keeps a probability for 15 possible causes: weak Wi-Fi, no DHCP address, router down, ISP outage, DNS failure, captive portal, a stale proxy or VPN, packet loss, a wrong clock, and more. It runs real, read-only network tests on Windows, macOS or Linux. After each result it updates every probability, then picks the test with the most **expected information gain per second**. When one cause is clearly ahead, it stops and explains it in plain English: numbered fix steps for your OS, who to call if it's the ISP's problem, and a ticket-ready report.

## Results

All numbers come from [`docs/RESULTS.md`](docs/RESULTS.md), which the code writes. None are typed by hand.

**Fault Lab:** 14 real faults injected into a network of Linux namespaces (router with NAT, DHCP and DNS, an "internet" with DNS and web servers), with the real CLI running in the client. Each scenario runs 3 times.

| | Diagnose | Fixed checklist | Helpdesk flowchart |
|---|---:|---:|---:|
| Correct verdicts | **42 / 42** | 14 / 14 | 14 / 14 |
| Tests per diagnosis | **6.4** | 13.1 | 5.6 |
| Seconds per diagnosis | **5.7** | 10.5 | 3.1 |

**Simulator:** 10,000 synthetic cases (seed 42) with noisy, realistic evidence.

| | Diagnose | Fixed checklist | Helpdesk flowchart |
|---|---:|---:|---:|
| Top-1 accuracy | 84.5% | 85.1% | 60.2% |
| Top-3 accuracy | 98.3% | 98.9% | 73.9% |
| Tests per diagnosis | **7.1** | 13.3 | 5.2 |
| Seconds per diagnosis | **10.1** | 19.9 | 6.6 |

What this shows, plainly:

- Diagnose matches the accuracy of running *every* test in about **half the tests and half the time**.
- A fixed flowchart is quicker, and on the lab's clean, textbook faults it's just as accurate. When evidence is noisy (a dropped ping, a firewall that blocks ICMP), it can't weigh one result against another, and its accuracy falls to 60%.
- Diagnose's confidence is calibrated, at least in the simulator. When it says it is at least 90% sure, it is right **93.6%** of the time. When it isn't sure, it says so, lists its top three causes and tells you what to check by hand.
- The simulator draws its cases from the same tables the model reasons with, so it flatters the model. The Fault Lab is the honest test. Both caveats are spelled out in RESULTS.md.

## Download

| Your computer | Download |
|---|---|
| Windows 10 or 11 | [Diagnose-Windows.exe](https://github.com/AdilKhan1113/diagnose/releases/latest/download/Diagnose-Windows.exe) |
| Mac with an M1 chip or newer | [Diagnose-Mac-AppleSilicon.dmg](https://github.com/AdilKhan1113/diagnose/releases/latest/download/Diagnose-Mac-AppleSilicon.dmg) |
| Older Mac with an Intel chip | [Diagnose-Mac-Intel.dmg](https://github.com/AdilKhan1113/diagnose/releases/latest/download/Diagnose-Mac-Intel.dmg) |

Double-click to open: no terminal or Python needed. The apps aren't signed with a paid developer certificate, so your system shows a warning the first time. The [release page](https://github.com/AdilKhan1113/diagnose/releases/latest) says how to continue. GitHub builds these files from this source code, then opens each app and makes it test itself.

On Linux, or if you prefer the terminal, use the quick start below.

## Quick start

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/AdilKhan1113/diagnose && cd diagnose
uv sync
```

```bash
uv run diagnose run
```

That diagnoses this computer. It only observes and never changes a setting. To try it without touching the network:

```bash
uv run diagnose run --demo hotel_wifi
```

```bash
uv run diagnose scenarios
```

Useful options: `--target example.com` (a specific site isn't working), `--report ticket.md` (or `.html` / `.json`), `--redact` (mask IPs, MACs, the Wi-Fi name and the hostname), `--allow-slow` (adds traceroute), `--json`.

The local web UI, with animated probability bars, "Why this test?", a copyable report and a demo scenario picker:

```bash
make serve
```

It serves on `http://127.0.0.1:8765` only. The same UI also comes as a **desktop app** for Windows and Mac: its own window and icon, no terminal or Python needed. With a checkout, after `make web`, you can open it with `uv run --extra desktop diagnose app`. To install as a standalone command, run `make dist` and then `pipx install dist/diagnose_net-*.whl`.

## How it works, in five lines

1. Start with a prior probability for each cause (`knowledge/priors.yaml`).
2. For every test still allowed, compute the expected information gain IG = H(P) − Σₒ P(o)·H(P | o), and divide it by the test's cost in seconds.
3. Run the best test for real, and update every probability with Bayes' theorem, in log space so tiny numbers never underflow.
4. Repeat until one cause reaches 90%, no test is worth running (IG < 0.05 bits), or 60 seconds are spent.
5. Report the cause, the 2–4 results that mattered most (with their likelihood ratios), the fix steps, and what to check if unsure.

The maths, with worked examples checked by the tests to 1e-12, is in [`docs/MATH.md`](docs/MATH.md). The design is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), and every judgement call is in [`docs/DECISIONS.md`](docs/DECISIONS.md).

## What's in the box

- **A knowledge base you can argue with.** 15 causes and 15 tests in YAML. Each of the 225 likelihood rows carries a one-line reason. Rows can differ by OS (a DHCP failure looks different on Windows and Linux). Nothing is ever exactly 0 or 1: a 0.01 floor means one noisy result can't permanently rule out the true cause.
- **Real probes for three OSes.** Every parser is tested against recorded output, including localised Windows text. Where possible they read language-independent sources: PowerShell JSON, `ip -j`, `system_profiler -json`. They catch classic traps, such as Windows counting "Destination host unreachable" as a reply.
- **Safety by construction.** No `shell=True` anywhere (checked by an AST test). Only listed endpoints are ever contacted (checked by recording every destination). No admin rights. Nothing is changed. Fix text never says to disable a firewall or antivirus.
- **A Fault Lab** that breaks a real network stack in 14 ways ([`lab/README.md`](lab/README.md)), and a simulator that compares strategies on identical cases.
- **Learned priors, kept local.** When you confirm a fix worked, that cause gets a little more prior weight on this computer next time (a Dirichlet update). Only confirmed causes count, never Diagnose's own guesses. `diagnose learn` shows or resets them.

## Limits

- **One fault at a time.** The model assumes exactly one cause. Two simultaneous faults (weak Wi-Fi *and* an ISP outage) produce the single cause that best explains everything, often with lower confidence. A multi-fault (noisy-OR) model is future work.
- **Results are treated as independent given the cause.** Related tests (two kinds of ping; several HTTP checks that all need DNS) can double-count shared evidence. MATH.md explains where this bites and how outcomes were defined to limit it.
- **The likelihoods are expert judgement.** They were checked and adjusted against the Fault Lab, not learned from real helpdesk data.
- **Wi-Fi faults can't be reproduced in the lab.** Weak signal, Wi-Fi disconnected and disabled adapters are covered by parser fixtures and demo scenarios instead.
- **Windows and macOS parser fixtures are reconstructed.** This was developed on Linux, so those fixtures follow the documented formats. CI also runs every probe on real Windows Server and macOS machines, but those have no Wi-Fi and an English display language. The Wi-Fi reading has been tried on one real Ubuntu laptop and one MacBook, but not yet on Windows. `diagnose capture-fixtures` records real ones; see [`tests/fixtures/README.md`](tests/fixtures/README.md).
- **Some ambiguity is real.** "Wi-Fi joined to nothing, and no cable link" can't say whether the machine normally uses Wi-Fi or a cable. Diagnose says it isn't sure, as a technician would have to ask.
- **Out of scope:** applying fixes, enterprise networking (802.1X, VLANs) and scanning other devices.

## Privacy

Nothing leaves your computer except the test requests themselves: pings, DNS queries and HTTP(S) requests to the public endpoints listed in [`config/endpoints.yaml`](config/endpoints.yaml) (Cloudflare and Google DNS, the operating systems' own connectivity-check URLs, two well-known HTTPS sites), your own router, and the one site you name, if any. There is no telemetry, no account and no upload. Reports are written to local files, and `--redact` masks personal identifiers before you share one.

## Development

```bash
make test
```

```bash
make lint
```

```bash
make cov
```

Coverage on the engine and parsers is gated at 90% in CI (currently about 97%). Other targets: `make simulate`, `make web-test`, `make e2e` and `make lab` (Linux, needs sudo). CI runs the tests on Windows, macOS and Linux, a real `diagnose run` on each, a simulator reproducibility check, the web tests and the Fault Lab. The Windows and Mac apps are built on their own systems, then opened and made to test themselves. A version tag publishes them as a release, together with a wheel.

## License

MIT

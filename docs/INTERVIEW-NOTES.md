# Interview notes

Five talking points, each with the short version first and then the detail to have ready. Numbers come from `docs/RESULTS.md`.

## 1. Why information gain beats a fixed checklist

**Short version:** a checklist runs every test in the same order whatever it has already learned. Diagnose asks "which test would tell me the most right now, per second?" Each result changes that answer, so it skips the tests whose result it can already predict.

- On the same evidence, Diagnose matched the checklist's accuracy in about half the tests and half the time. In the Fault Lab that was 42/42 correct with 6.4 tests (5.7 s), against 13.1 tests (10.5 s). In the simulator it was 84.5% against 85.1%, with 7.1 tests against 13.3.
- Example: on hotel Wi-Fi, after "the IP address came from DHCP" and "the clock is fine", the captive-portal check has the highest information gain. It is the test that best separates "no fault" from "sign-in page". One result moves the sign-in page from 13% to 90%, and the run stops after 3 tests.
- The cost weighting matters. With λ = 0 (ignore time), it picks the single most informative test, which can be a 5-second ping series when a half-second adapter check would rule out half the causes first. With λ = 1 it optimises bits per second.
- Be honest about the flowchart. On clean textbook faults a hand-written flowchart was just as accurate in the lab, and faster. It falls apart when evidence is noisy (60% in the simulator), because it can't weigh a surprising result against the others. A flowchart also never tells you how sure it is.

## 2. Why the likelihood floor matters

**Short version:** if any test result is "impossible" under a cause (probability 0), seeing it once rules that cause out forever, because 0 × anything = 0. Real networks are noisy, so every likelihood is floored at 1%.

- One lost ping, a firewall that drops ICMP, or a parser misreading one line of German `ipconfig` output must not permanently delete the true answer.
- With the floor, one contradicting result multiplies a cause's odds by about 1/99. That is a strong push, and later evidence can still overturn it.
- Side effect, by design: no single test can make the engine more than about 99% sure. Confidence has to come from several results agreeing.
- The floor is applied when the YAML loads, and renormalised so each row still sums to 1. Property tests check that the result never drops below the floor and keeps the original order.

## 3. How the parsers stay reliable across OSes

**Short version:** prefer sources that don't depend on language, keep parsers pure, test them against recorded output, and degrade to "inconclusive" rather than guess.

- Windows `ipconfig` and `netsh` translate their labels ("Default Gateway" becomes "Standardgateway"). So the Windows probe reads PowerShell's `Get-NetIPAddress` / `Get-NetRoute` as JSON, which is the same in every language. Text parsing is the fallback when PowerShell is blocked.
- Language-independent tokens still exist in text output: Windows ping replies always contain `TTL=`, and `route print`'s numeric columns never change.
- A favourite trap: Windows counts "Reply from 192.168.1.5: Destination host unreachable" as a *received* packet, so the summary says 0% loss when nothing came back. The parser only counts lines with `TTL=`, and a fixture pins that behaviour.
- `ConvertTo-Json` returns an object instead of a one-element list, and Windows PowerShell 5.1 writes enums as numbers where PowerShell 7 writes names. There are fixtures for both.
- Every parser is a pure function from text to data, so it is tested against `tests/fixtures/` (normal, edge and broken cases). The Windows and macOS fixtures are reconstructed from documented formats (I developed on Linux), which is said openly. `diagnose capture-fixtures` records real ones.

## 4. What the Fault Lab proves, and what it can't

**Short version:** it proves the whole chain works on a real network stack: probes, parsers, timeouts, model and verdict. It can't prove the priors match real helpdesk traffic.

- Four Linux network namespaces: client, switch, router (NAT, DHCP, DNS via dnsmasq), and an "internet" that owns 1.1.1.1, 8.8.8.8 and some web servers. Each fault is real: the router's DHCP stopped, its WAN cut, DNS blocked, HTTP redirected to a login page, 30% packet loss, the client's clock two days behind.
- The switch is a detail worth mentioning: without it, stopping the router's interface drops the client's carrier, and a dead router looks like an unplugged cable.
- It found real problems that the simulator never could. The simulator draws its cases from the model's own tables, so it can't contradict them.
  - **OS behaviour:** on Linux a DHCP failure leaves *no* address, while Windows self-assigns 169.254.x.x. One averaged table was right on average and wrong for every OS, so the knowledge base gained per-OS rows.
  - **Timeouts:** with DNS dead, every HTTPS request blocked for 10 s or more in the OS resolver, which httpx's timeouts don't cover. HTTP probes now pre-resolve with a hard timeout.
- Limits: there are no radios in namespaces, so Wi-Fi faults are covered by fixtures and demos instead. It can't reproduce two faults at once or a flaky driver, and the network is tidier than real ones.

## 5. How this maps to helpdesk work

**Short version:** it's first-line triage, done methodically, ending in a ticket an escalation team can act on.

- **Triage:** physical layer, then addressing, routing, DNS and the web. That's the order a technician thinks in, except that Diagnose skips steps whose result it can already predict.
- **Asking the right question:** "Is there a specific site that isn't working?" changes the hypothesis set. A site that's down is only a possible cause if a site was named.
- **Knowing when to escalate:** a verdict below 90% says so, lists the top three causes, and says what to check by hand. Each fault that belongs to someone else (ISP, hotel front desk, office IT) comes with what to tell them: "My router is reachable but there's no internet beyond it; I've restarted the modem."
- **Ticket notes:** one click copies a Markdown report with every test, its raw values, the belief table and the fix steps. `--redact` masks IPs, MACs, the Wi-Fi name and the hostname, but keeps them distinguishable (`[private-IP-1]` versus `[APIPA-IP-1]`), so a redacted ticket is still useful.
- **Safe by default:** it never changes a setting and needs no admin rights, so anyone can run it before calling the helpdesk.

## Stories worth telling (real debugging from this build)

- **The stopping-rule bug.** The spec says "stop when no remaining test has information gain ≥ 0.05 bits". My first version stopped when the *best-scoring* test fell below that, so a cheap, useless test could hide an expensive, useful one. The weak-Wi-Fi demo stopped at 89% with the 20-ping loss test still worth running. I fixed it, added a regression test, and logged it in DECISIONS.md.
- **Splitting "weak" Wi-Fi.** −72 dBm (marginal) and −88 dBm (unusable) were one outcome, so the model couldn't separate weak Wi-Fi from congestion. Splitting the outcome at −80 dBm matched how a technician reads signal bars.
- **Green locally, wrong on real machines.** All tests passed on Linux, then the first CI runs on real Windows and macOS showed what reconstructed fixtures couldn't: redirected output crashed on Windows (cp1252 can't encode `→`), every Mac looked like a VPN user (macOS keeps its own `utun` interfaces), and a laptop on a full-tunnel VPN had its tunnel mistaken for a badly configured LAN. Each fix has a regression test, and CI now runs every probe on all three systems.
- **A flaky lab, and a wrong first theory.** The lab failed at random on GitHub. I blamed a shell pipeline, fixed it, and it failed again. So I made the lab print its service logs, and they named the cause: two DNS servers in separate network namespaces racing for the same pid file. Measured before and after: 7 failures in 60 starts, then 0.
- **A reverse DNS lookup that broke the lab.** Python's `HTTPServer` looks up its own hostname before it starts listening. Inside a namespace that lookup went to an unreachable nameserver, so the captive-portal server came up seconds late.

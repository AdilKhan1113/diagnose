# Fault Lab

The Fault Lab breaks a real network on purpose and checks whether Diagnose names the fault correctly. It is the project's strongest evidence, because nothing in it comes from the model: the faults are real, the probes are the real ones, and the outcomes are whatever the Linux network stack produces.

## Topology

Four Linux network namespaces stand in for a small home or office network:

```
[diag-client] eth0 ── sw-c [diag-switch: br0] sw-r ── lan0 [diag-router] wan0 ── isp0 [diag-net]
  DHCP client               a dumb switch              NAT, DHCP, DNS           "the internet":
  runs Diagnose                                        (dnsmasq)                1.1.1.1, 8.8.8.8, DNS,
                                                                                HTTP and HTTPS servers
```

- **client:** gets its address from the router over DHCP (BusyBox `udhcpc`). The real `diagnose run --json` runs here, with `lab/endpoints.lab.yaml` as its allow-list.
- **switch:** a Linux bridge. With it, stopping the router doesn't drop the client's link, as with a real switch or access point. Without it, a dead router would look like an unplugged cable.
- **router:** NAT (iptables MASQUERADE), DHCP and a DNS forwarder (dnsmasq), like a home router. The WAN side sits in carrier-grade NAT space (100.64.0.0/30), as with many ISPs.
- **internet:** owns 1.1.1.1 and 8.8.8.8 (they answer ping and DNS), an "ISP resolver", a connectivity-check server (`/generate_204`), an HTTPS site signed by a lab certificate authority, and `shop.lab.test`, the site a user might name.

Nothing leaves the machine: the lab endpoints only exist inside the namespaces.

## Scenarios

One file per fault in `scenarios/`, each with its expected cause, a setup script and a teardown script. The scripts use the helpers in `net/lib.sh` (`cli`, `rtr`, `net` run a command in the client, router or internet namespace).

| Scenario | Fault injected | Expected |
|---|---|---|
| `no_fault` | nothing | `no_fault` |
| `dhcp_failure` | router DHCP stopped, client lease removed | `dhcp_failure` |
| `dhcp_failure_apipa` | as above, then a self-assigned 169.254.x.x address | `dhcp_failure` |
| `bad_static_config` | static address in the wrong subnet; Linux refuses the gateway | `bad_static_config` |
| `bad_static_gateway_outside` | wrong subnet with the gateway forced on-link (the Windows behaviour) | `bad_static_config` |
| `gateway_down` | router LAN interface down (switch keeps the link up) | `gateway_down` |
| `upstream_down` | router WAN interface down | `upstream_down` |
| `dns_misconfigured` | port 53 to the configured DNS server blocked; public resolvers allowed | `dns_misconfigured` |
| `dns_failure` | all DNS blocked at the router | `dns_failure` |
| `captive_portal` | HTTP redirected to a login page, everything else blocked | `captive_portal` |
| `congestion` | 30% loss and 300 ms delay upstream | `congestion` |
| `clock_skew` | client clock two days behind (libfaketime, Diagnose process only) | `clock_skew` |
| `proxy_or_vpn` | dead HTTP proxy in the environment | `proxy_or_vpn` |
| `site_down` | the named site (`shop.lab.test`) refuses connections | `site_down` |

For each scenario the runner builds a fresh topology, injects the fault, and runs Diagnose `--repeats` times. It then does one more run with every test, the fixed-checklist baseline, on the same broken network, and feeds that run's results to the decision tree. Results go to `lab/out/results.json` and the "Fault Lab" section of `docs/RESULTS.md`.

## Running it

Linux only, as root (namespaces, iptables and raw sockets need it). On Ubuntu:

```bash
sudo apt-get install -y iproute2 iptables dnsmasq-base busybox faketime openssl iputils-ping
```

```bash
make lab
```

That runs `sudo env "PATH=$PATH" uv run python lab/run_lab.py --repeats 3`. For a single scenario, without touching RESULTS.md:

```bash
sudo env "PATH=$PATH" uv run python lab/run_lab.py --repeats 1 --only captive_portal --no-write
```

A full run takes several minutes, because failing networks are slow by nature (timeouts). If a run is interrupted, `sudo bash -c 'source lab/net/lib.sh; topology_down'` removes the namespaces.

## Two substitutions, and why

- **Congestion without `tc netem`.** Some kernels (including the sandbox this project was built in) don't ship the `sch_netem` module. The scenario tries netem first. If it's missing, it drops 30% of forwarded packets with iptables `statistic` and answers pings with `services/slow_echo.py`, a small user-space ICMP responder that adds 300 ms and drops 30%. The kernel's own echo replies are switched off for this. Either way the client's real `ping` measures real loss and latency. RESULTS.md records which method was used.
- **Clock skew with libfaketime.** Containers share the kernel clock, so the scenario shifts the clock of the Diagnose process only. The lab's HTTPS certificate is issued one hour before the run, so a clock two days behind makes it "not yet valid", as with a freshly renewed certificate. Against a certificate issued months ago a two-day skew wouldn't break TLS, and field failures usually involve bigger skews (a flat CMOS battery). The `clock_check` test catches both.

## What the lab proves, and what it can't

It proves that the probes read real failures correctly (including the timeouts and odd error paths real networks produce), and that the model, given those readings, names the right cause.

It can't prove that the priors match real helpdesk traffic. It also can't reproduce Wi-Fi faults (no radios in namespaces), Windows- and macOS-specific behaviour, or messy real-world cases such as two faults at once or a flaky driver. Wi-Fi and adapter faults are covered by parser fixtures and the demo backend instead.

## CI

The lab job runs on GitHub's Ubuntu runners, which have passwordless sudo and netem. See `.github/workflows/lab.yml`. It runs on pushes to `main` and on demand.

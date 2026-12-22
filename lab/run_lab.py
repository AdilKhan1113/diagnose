"""Fault Lab: inject real network faults into Linux network namespaces and check what Diagnose concludes.

For every scenario in lab/scenarios/:
  1. build a fresh topology (client, switch, router with NAT/DHCP/DNS, and "the internet")
  2. give the client a DHCP lease, then run the scenario's setup script to break something
  3. run the real `diagnose run --json` inside the client namespace, --repeats times
  4. run it once more with every test (the fixed-checklist baseline), on the same broken network
  5. run the teardown script and destroy the topology

Results go to lab/out/results.json and to the lab section of docs/RESULTS.md. Needs root (Linux only).

    sudo env "PATH=$PATH" uv run python lab/run_lab.py --repeats 3
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "lab"
OUT = LAB / "out"
LIB = LAB / "net" / "lib.sh"
REQUIRED_TOOLS = ("ip", "iptables", "dnsmasq", "busybox", "faketime", "openssl", "ping", "ss")

sys.path.insert(0, str(ROOT))
from diagnose.knowledge import load_knowledge  # noqa: E402
from diagnose.resultsdoc import replace_section  # noqa: E402
from diagnose.sim.cases import Case  # noqa: E402
from diagnose.sim.strategies import decision_tree  # noqa: E402


@dataclass
class Scenario:
    id: str
    expected: str
    description: str
    setup: str
    teardown: str
    target: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    wrapper: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> Scenario:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(**data)


# ---- shell helpers ------------------------------------------------------------------------------------------
def bash(script: str, check: bool = True, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, LAB_DIR=str(LAB), LAB_OUT=str(OUT), LAB_PY=shutil.which("python3") or "python3")
    full = f"set -euo pipefail\nsource {LIB}\n{script}\n"
    proc = subprocess.run(["bash", "-c", full], env=env, capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise RuntimeError(f"lab script failed ({proc.returncode}):\n{script}\n--- stderr ---\n{proc.stderr}")
    return proc


def make_certs() -> Path:
    """A lab CA (issued a year ago) and a server certificate issued one hour ago, both via faketime."""
    certs = OUT / "certs"
    certs.mkdir(parents=True, exist_ok=True)
    ext = certs / "ext.cnf"
    ext.write_text(
        "subjectAltName=DNS:secure.lab.test,DNS:shop.lab.test,DNS:check.lab.test\n"
        "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\n",
        encoding="utf-8",
    )
    ca_ext = certs / "ca.cnf"
    ca_ext.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=v3\n[dn]\n[v3]\n"
        "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign,cRLSign\n"
        "subjectKeyIdentifier=hash\n",
        encoding="utf-8",
    )
    run = lambda *a: subprocess.run(a, check=True, capture_output=True, cwd=certs)  # noqa: E731
    run("faketime", "-f", "-365d", "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key",
        "-out", "ca.pem", "-days", "3650", "-subj", "/CN=Diagnose Fault Lab CA", "-config", str(ca_ext))  # fmt: skip
    run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", "server.key", "-out", "server.csr",
        "-subj", "/CN=secure.lab.test")  # fmt: skip
    run("faketime", "-f", "-1h", "openssl", "x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
        "-CAcreateserial", "-out", "server.pem", "-days", "30", "-extfile", str(ext))  # fmt: skip
    return certs / "ca.pem"


def write_endpoints(ca: Path) -> Path:
    template = yaml.safe_load((LAB / "endpoints.lab.yaml").read_text(encoding="utf-8"))
    template["ca_bundle"] = str(ca)
    path = OUT / "endpoints.yaml"
    path.write_text(yaml.safe_dump(template, sort_keys=False), encoding="utf-8")
    return path


def diagnose_in_client(scn: Scenario, endpoints: Path, run_all: bool = False) -> tuple[dict[str, Any], float]:
    env = [
        f"PATH={os.environ.get('PATH', '/usr/sbin:/usr/bin:/sbin:/bin')}",
        "HOME=/root",
        "LANG=C.UTF-8",
        f"DIAGNOSE_ENDPOINTS={endpoints}",
        *[f"{k}={v}" for k, v in scn.env.items()],
    ]
    argv = ["ip", "netns", "exec", "diag-client", "env", "-i", *env, *scn.wrapper,
            sys.executable, "-m", "diagnose", "run", "--json", "--no-input"]  # fmt: skip
    if scn.target:
        argv += ["--target", scn.target]
    if run_all:
        argv += ["--run-all"]
    start = time.monotonic()
    proc = subprocess.run(argv, capture_output=True, text=True, timeout=900, cwd=ROOT)
    wall = time.monotonic() - start
    if proc.returncode != 0:
        raise RuntimeError(f"diagnose failed in {scn.id}:\n{proc.stderr[-3000:]}")
    return json.loads(proc.stdout), wall


# ---- one scenario ---------------------------------------------------------------------------------------------
def run_scenario(scn: Scenario, endpoints: Path, repeats: int, kb: Any) -> dict[str, Any]:
    bash("topology_down", check=False)
    try:
        bash("topology_up")
        bash("client_dhcp")
        bash(scn.setup)
        runs = []
        for _ in range(repeats):
            doc, wall = diagnose_in_client(scn, endpoints)
            runs.append(_summarise(doc, wall, scn.expected))
        full_doc, full_wall = diagnose_in_client(scn, endpoints, run_all=True)
        full = _summarise(full_doc, full_wall, scn.expected)
        outcomes = {s["test_id"]: s["outcome"] for s in full_doc["result"]["steps"]}
        case = Case(0, scn.expected, scn.target, outcomes)
        tree = decision_tree(kb, case)
        bash(scn.teardown, check=False)
        method = (
            (OUT / "congestion_method").read_text(encoding="utf-8").strip()
            if scn.id == "congestion"
            else None
        )
        return {
            "id": scn.id,
            "expected": scn.expected,
            "description": " ".join(scn.description.split()),
            "runs": runs,
            "checklist": full,
            "checklist_outcomes": outcomes,
            "tree": {
                "verdict": tree.ranked[0],
                "correct": tree.ranked[0] == scn.expected,
                "tests": len(tree.tests),
                "seconds": sum(full_doc_duration(full_doc, t) for t in tree.tests),
            },
            "note": method,
        }
    finally:
        bash("topology_down", check=False)


def full_doc_duration(doc: dict[str, Any], test_id: str) -> float:
    for s in doc["result"]["steps"]:
        if s["test_id"] == test_id:
            return float(s["duration"])
    return 0.0


def _summarise(doc: dict[str, Any], wall: float, expected: str) -> dict[str, Any]:
    r = doc["result"]
    v = r["verdict"]
    return {
        "verdict": v["hypothesis"],
        "correct": v["hypothesis"] == expected,
        "confidence": v["confidence"],
        "confident": v["confident"],
        "stop_reason": v["stop_reason"],
        "tests": len(r["steps"]),
        "seconds": r["elapsed_s"],
        "wall_seconds": wall,
        "trace": [
            {
                "test": s["test_id"],
                "outcome": s["outcome"],
                "seconds": round(s["duration"], 2),
                "top": [[b["id"], round(b["p"], 3)] for b in s["belief_after"][:3]],
            }
            for s in r["steps"]
        ],
    }


# ---- results --------------------------------------------------------------------------------------------------
def section(
    results: list[dict[str, Any]], repeats: int, kb: Any, command: str, meta: dict[str, Any] | None = None
) -> str:
    meta = meta or {
        "date": dt.date.today().isoformat(),
        "platform": f"{platform.system()} {platform.release()}",
    }
    name = {h.id: h.name for h in kb.hypotheses}
    runs = [r for s in results for r in s["runs"]]
    correct = sum(r["correct"] for r in runs)
    cl_correct = sum(s["checklist"]["correct"] for s in results)
    tree_correct = sum(s["tree"]["correct"] for s in results)
    mean = lambda xs: statistics.fmean(xs) if xs else 0.0  # noqa: E731
    lines = [
        "## Fault Lab",
        "",
        f"Generated by `{command}` on {meta['date']} ({meta['platform']}), "
        f"{len(results)} scenarios × {repeats} runs. Each scenario injects a real fault into a network of Linux "
        'namespaces (client → switch → router with NAT/DHCP/DNS → "internet") and runs the real '
        "`diagnose run` inside the client. The checklist column is one extra run of every test on the same broken "
        "network; the decision tree reads that run's results.",
        "",
        "| Summary | Diagnose | Fixed checklist | Decision tree |",
        "| :--- | ---: | ---: | ---: |",
        f"| Correct verdicts | {correct}/{len(runs)} ({correct / max(len(runs), 1):.0%}) | "
        f"{cl_correct}/{len(results)} ({cl_correct / max(len(results), 1):.0%}) | "
        f"{tree_correct}/{len(results)} ({tree_correct / max(len(results), 1):.0%}) |",
        f"| Mean tests run | {mean([r['tests'] for r in runs]):.1f} | "
        f"{mean([s['checklist']['tests'] for s in results]):.1f} | {mean([s['tree']['tests'] for s in results]):.1f} |",
        f"| Mean measured seconds | {mean([r['seconds'] for r in runs]):.1f} | "
        f"{mean([s['checklist']['seconds'] for s in results]):.1f} | {mean([s['tree']['seconds'] for s in results]):.1f} |",
        "",
        "| Scenario | Expected cause | Diagnose verdicts | Confidence | Tests | Seconds | Checklist | Tree |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | :--- | :--- |",
    ]
    for s in results:
        rs = s["runs"]
        verdicts = {}
        for r in rs:
            verdicts[r["verdict"]] = verdicts.get(r["verdict"], 0) + 1
        vtext = ", ".join(f"{'✓' if v == s['expected'] else '✗'} `{v}` ×{n}" for v, n in verdicts.items())
        cl = s["checklist"]
        lines.append(
            f"| `{s['id']}` | {name[s['expected']]} | {vtext} | {mean([r['confidence'] for r in rs]):.0%} | "
            f"{mean([r['tests'] for r in rs]):.1f} | {mean([r['seconds'] for r in rs]):.1f} | "
            f"{'✓' if cl['correct'] else '✗ `' + cl['verdict'] + '`'} ({cl['tests']} tests, {cl['seconds']:.0f} s) | "
            f"{'✓' if s['tree']['correct'] else '✗ `' + s['tree']['verdict'] + '`'} |"
        )
    tree_rate = tree_correct / max(len(results), 1)
    lines += [
        "",
        "How to read this: every Diagnose run named the injected fault"
        if correct == len(runs)
        else f"Diagnose named the injected fault in {correct} of {len(runs)} runs",
    ]
    lines[-1] += (
        f", using {mean([r['tests'] for r in runs]):.1f} tests on average against the checklist's "
        f"{mean([s['checklist']['tests'] for s in results]):.1f}. "
    )
    if tree_rate == 1.0:
        lines[-1] += (
            "The decision tree also got every lab case right, and faster: these are clean, single, textbook "
            "faults, exactly what a helpdesk flowchart is written for. Its weakness shows when the evidence is "
            "noisy or ambiguous (see the simulator section), where it has no way to weigh one result against another."
        )
    notes = [s for s in results if s.get("note")]
    if notes:
        lines += ["", *[f"- `{s['id']}`: {s['note']}" for s in notes]]
    wrong = [(s, r) for s in results for r in s["runs"] if not r["correct"]]
    lines += ["", "### Wrong answers, with their belief traces", ""]
    if not wrong:
        lines.append("None: every Diagnose run named the injected fault.")
    for s, r in wrong:
        lines += [
            f"**`{s['id']}`**: expected `{s['expected']}`, Diagnose said `{r['verdict']}` "
            f"({r['confidence']:.0%}, stopped: {r['stop_reason']}).",
            "",
            "| # | Test | Outcome | Top three afterwards |",
            "| ---: | :--- | :--- | :--- |",
        ]
        for i, t in enumerate(r["trace"], 1):
            top = ", ".join(f"`{h}` {p:.0%}" for h, p in t["top"])
            lines.append(f"| {i} | {t['test']} | {t['outcome']} | {top} |")
        lines.append("")
    lines += [
        "",
        "Not covered by the lab: `wifi_weak`, `wifi_disconnected` and `adapter_down` can't be reproduced with "
        "virtual Ethernet in containers. They are covered by parser fixtures (netsh, iw, /proc/net/wireless, "
        "system_profiler) and by the demo scenarios on the fake backend.",
        "",
        "The lab is a real network stack, but a small and tidy one. It proves the probes read real failures "
        "correctly and the model names them. It can't prove the priors match the field, or reproduce messy "
        "real-world faults (a flaky Wi-Fi driver, two faults at once).",
    ]
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--only", nargs="*", help="Scenario ids to run (default: all).")
    ap.add_argument("--results", type=Path, default=ROOT / "docs" / "RESULTS.md")
    ap.add_argument("--no-write", action="store_true", help="Don't update RESULTS.md.")
    ap.add_argument(
        "--from-results",
        type=Path,
        help="Rebuild the RESULTS.md section from a saved results file (no root needed), e.g. docs/lab-results.json.",
    )
    args = ap.parse_args()
    if args.from_results:
        saved = json.loads(args.from_results.read_text(encoding="utf-8"))
        meta_info, saved_results = saved["meta"], saved["results"]
        replace_section(
            args.results,
            "lab",
            section(saved_results, meta_info["repeats"], load_knowledge(), meta_info["command"], meta_info),
        )
        print(f"Rebuilt the lab section of {args.results} from {args.from_results}")
        return
    if platform.system() != "Linux" or os.geteuid() != 0:
        sys.exit("The Fault Lab needs Linux and root (network namespaces). See lab/README.md.")
    missing = [t for t in REQUIRED_TOOLS if shutil.which(t) is None]
    if missing:
        sys.exit(f"Missing tools: {', '.join(missing)}. On Ubuntu: apt-get install iproute2 iptables "
                 "dnsmasq-base busybox faketime openssl iputils-ping")  # fmt: skip

    kb = load_knowledge()
    OUT.mkdir(parents=True, exist_ok=True)
    endpoints = write_endpoints(make_certs())
    scenarios = [Scenario.load(p) for p in sorted((LAB / "scenarios").glob("*.yaml"))]
    if args.only:
        scenarios = [s for s in scenarios if s.id in args.only]
    results = []
    for scn in scenarios:
        print(f"→ {scn.id} (expect {scn.expected})", flush=True)
        res = run_scenario(scn, endpoints, args.repeats, kb)
        got = ", ".join(
            f"{r['verdict']} {r['confidence']:.0%} in {r['tests']} tests/{r['seconds']:.1f}s"
            for r in res["runs"]
        )
        print(f"   {got}; checklist {res['checklist']['verdict']}", flush=True)
        results.append(res)
    command = f"make lab (python lab/run_lab.py --repeats {args.repeats})"
    meta_info = {
        "repeats": args.repeats,
        "command": command,
        "date": dt.date.today().isoformat(),
        "platform": f"{platform.system()} {platform.release()}",
    }
    payload = json.dumps({"meta": meta_info, "results": results}, indent=2)
    (OUT / "results.json").write_text(payload, encoding="utf-8")
    if not args.no_write and not args.only:
        (ROOT / "docs" / "lab-results.json").write_text(payload + "\n", encoding="utf-8")
        replace_section(args.results, "lab", section(results, args.repeats, kb, command, meta_info))
        print(f"Wrote the lab section of {args.results} and docs/lab-results.json")
    total = [r for s in results for r in s["runs"]]
    print(f"Diagnose correct: {sum(r['correct'] for r in total)}/{len(total)}")


if __name__ == "__main__":
    main()

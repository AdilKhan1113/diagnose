"""Check a `diagnose run --run-all --json` report from a healthy machine (used by CI on every OS).

    python scripts/check_report.py report-all.json

The verdict isn't checked: CI networks are odd (some block ping). What must hold is that every probe ran
without an internal error, and that the facts true of any CI runner were read correctly.
"""

import json
import sys
from pathlib import Path

MUST_BE = {
    "link_status": {"up"},
    "ip_config": {"dhcp_ok", "static_ok"},
    "dns_system": {"ok", "slow"},
    "captive_check": {"clean"},
    "https_check": {"ok"},
    "clock_check": {"ok"},
    "proxy_check": {"none"},
}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which has no arrows
    sys.stderr.reconfigure(encoding="utf-8")
    result = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["result"]
    steps = {s["test_id"]: s for s in result["steps"]}
    problems = [f"{t}: probe error: {s['error']}" for t, s in steps.items() if s["error"]]
    for test, allowed in MUST_BE.items():
        got = steps[test]["outcome"] if test in steps else "not run"
        if got not in allowed:
            problems.append(f"{test}: got {got}, expected one of {sorted(allowed)}")
    for t, s in steps.items():
        print(f"{t:18} {s['outcome']:14} {s['duration']:5.1f}s  {s['summary']}")
    if problems:
        sys.exit("\n" + "\n".join(problems))
    print(f"\nAll {len(steps)} probes ran without errors.")


if __name__ == "__main__":
    main()

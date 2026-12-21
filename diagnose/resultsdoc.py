"""docs/RESULTS.md is generated. Each generator owns one marked section and replaces only that.

    <!-- BEGIN simulator -->
    ...generated...
    <!-- END simulator -->

Hand-written text outside the markers survives regeneration; the numbers inside never come from a human.
"""

from __future__ import annotations

import re
from pathlib import Path

HEADER = """# Results

Every number on this page is written by code: `diagnose simulate` writes the simulator section and
`make lab` writes the Fault Lab section. Nothing between the generated-section markers is edited by hand.
To reproduce a section, run the command shown at its top.
"""

SECTIONS = ("simulator", "lab")


def _markers(name: str) -> tuple[str, str]:
    return f"<!-- BEGIN {name} -->", f"<!-- END {name} -->"


def replace_section(path: Path, name: str, content: str) -> None:
    if name not in SECTIONS:
        raise ValueError(f"unknown section {name!r}")
    begin, end = _markers(name)
    block = f"{begin}\n{content.strip()}\n{end}"
    text = path.read_text(encoding="utf-8") if path.exists() else HEADER
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.DOTALL)
    if pattern.search(text):
        text = pattern.sub(lambda _m: block, text)
    else:
        # Keep sections in a fixed order: simulator first, lab second.
        if name == "simulator":
            lab_begin, _ = _markers("lab")
            if lab_begin in text:
                text = text.replace(lab_begin, block + "\n\n" + lab_begin, 1)
            else:
                text = text.rstrip() + "\n\n" + block + "\n"
        else:
            text = text.rstrip() + "\n\n" + block + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def read_section(path: Path, name: str) -> str | None:
    begin, end = _markers(name)
    if not path.exists():
        return None
    m = re.search(
        re.escape(begin) + r"\n(.*?)\n" + re.escape(end), path.read_text(encoding="utf-8"), re.DOTALL
    )
    return m.group(1) if m else None

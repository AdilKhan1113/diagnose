"""Where the data files live, in a source checkout and in an installed wheel.

Order of lookup for each data folder:
  1. $DIAGNOSE_DATA_DIR/<name> if that variable is set (used by the Fault Lab and tests)
  2. <package>/_data/<name>    (installed wheel: hatch force-includes knowledge/ and config/)
  3. <repo root>/<name>        (source checkout / editable install)
"""

from __future__ import annotations

import os
from pathlib import Path

_PKG = Path(__file__).resolve().parent


def _data_dir(name: str) -> Path:
    override = os.environ.get("DIAGNOSE_DATA_DIR")
    candidates = []
    if override:
        candidates.append(Path(override) / name)
    candidates += [_PKG / "_data" / name, _PKG.parent / name]
    for c in candidates:
        if c.is_dir():
            return c
    raise FileNotFoundError(f"cannot find the {name!r} data folder (looked in {candidates})")


def knowledge_dir() -> Path:
    return _data_dir("knowledge")


def config_dir() -> Path:
    return _data_dir("config")


def scenarios_dir() -> Path:
    return _PKG / "scenarios"


def user_data_dir() -> Path:
    """Per-user local storage (learned priors). Never synced or uploaded anywhere."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif os.uname().sysname == "Darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "diagnose"

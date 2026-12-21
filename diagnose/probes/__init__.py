"""Probe backends: real (Windows, Linux, macOS) and fake (scenario replay)."""

from __future__ import annotations

import sys

from diagnose.probes.base import Prober
from diagnose.probes.system import SystemProber


def get_prober(platform: str | None = None) -> SystemProber:
    """The real prober for this machine (or for `platform`, e.g. in tests)."""
    plat = platform or sys.platform
    if plat.startswith("win"):
        from diagnose.probes.windows import WindowsProber

        return WindowsProber()
    if plat == "darwin":
        from diagnose.probes.macos import MacProber

        return MacProber()
    from diagnose.probes.linux import LinuxProber

    return LinuxProber()


__all__ = ["Prober", "get_prober"]

"""Ping output, for Windows (any language) and Unix (Linux iputils, BusyBox, macOS/BSD)."""

from __future__ import annotations

import re

from diagnose.probes.parsers.types import PingStats

# Windows reply lines always contain "TTL=" (the token is not translated), e.g.
#   Reply from 1.1.1.1: bytes=32 time=12ms TTL=57          (English)
#   Antwort von 1.1.1.1: Bytes=32 Zeit=12ms TTL=57         (German)
#   Réponse de 1.1.1.1 : octets=32 temps=12 ms TTL=57      (French)
#   Respuesta desde 1.1.1.1: bytes=32 tiempo<1m TTL=57     (Spanish: "<1m")
# A "Destination host unreachable" reply from the local gateway has no TTL= and is NOT a success:
# Windows counts it as "received" in its summary, which is a classic trap.
_WIN_TTL = re.compile(r"TTL=\d+", re.IGNORECASE)
_WIN_TIME = re.compile(r"[=<]\s*(\d+(?:[.,]\d+)?)\s*ms?\b", re.IGNORECASE)
# The summary line's numbers: "Sent = 4, Received = 4, Lost = 0 (0% loss)" and its translations.
# Japanese and Chinese builds use the ideographic comma.
_WIN_SUMMARY = re.compile(r"=\s*(\d+)\s*[,、，]\s*\S[^=]*=\s*(\d+)\s*[,、，]\s*\S[^=]*=\s*(\d+)\s*[(（]")


def parse_ping_windows(text: str, expected: int | None = None) -> PingStats | None:
    """Parse Windows `ping -n N` output. Returns None when the text isn't ping output at all."""
    replies: list[float] = []
    for line in text.splitlines():
        ttl = _WIN_TTL.search(line)
        if not ttl:
            continue
        # The time is the measurement just before TTL=; take the last "=N ms" / "<N ms" before it.
        head = line[: ttl.start()]
        times = _WIN_TIME.findall(head)
        if times:
            replies.append(float(times[-1].replace(",", ".")))
        else:
            replies.append(0.0)
    sent = None
    m = _WIN_SUMMARY.search(text)
    if m:
        sent = int(m.group(1))
    if sent is None:
        sent = expected
    if sent is None:
        if not replies:
            return None
        sent = len(replies)
    return PingStats(sent=sent, received=min(len(replies), sent), rtts_ms=tuple(replies))


# Unix reply lines: "64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=12.3 ms" (iputils, BSD, BusyBox)
_UNIX_REPLY = re.compile(r"\bbytes from\b.*?\btime[=<]\s*([\d.]+)\s*ms", re.IGNORECASE)
_UNIX_SUMMARY = re.compile(r"(\d+)\s+packets transmitted,\s*(\d+)\s+(?:packets\s+)?received", re.IGNORECASE)


def parse_ping_unix(text: str, expected: int | None = None) -> PingStats | None:
    """Parse Linux/macOS/BusyBox `ping -c N` output (run with LC_ALL=C, so English)."""
    rtts = tuple(float(x) for x in _UNIX_REPLY.findall(text))
    m = _UNIX_SUMMARY.search(text)
    if m:
        sent, received = int(m.group(1)), int(m.group(2))
        # Duplicate replies (DUP!) can make received > transmitted; count at most one per packet.
        return PingStats(sent=sent, received=min(received, sent), rtts_ms=rtts[:sent])
    if rtts:
        sent = expected or len(rtts)
        return PingStats(sent=sent, received=min(len(rtts), sent), rtts_ms=rtts)
    if expected is not None and re.search(r"\bPING\b", text):
        return PingStats(sent=expected, received=0)
    return None

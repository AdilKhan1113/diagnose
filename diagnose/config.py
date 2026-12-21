"""Endpoint configuration: the fixed list of external hosts Diagnose may contact."""

from __future__ import annotations

import ipaddress
import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field

from diagnose.paths import config_dir


class ConnectivityCheck(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    url: str
    expect_status: int
    expect_body: str | None = None


class Endpoints(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    public_ips: list[str] = Field(min_length=1)
    public_resolvers: list[str] = Field(min_length=1)
    dns_names: list[str] = Field(min_length=1)
    connectivity_checks: list[ConnectivityCheck] = Field(min_length=1)
    https_urls: list[str] = Field(min_length=1)
    clock_urls: list[str] = Field(min_length=1)
    traceroute_target: str
    # Extra CA bundle to trust in addition to the system/certifi store. Only the Fault Lab sets this,
    # because its "internet" uses a lab certificate authority.
    ca_bundle: str | None = None

    def allowed_hosts(self) -> frozenset[str]:
        """Every hostname or IP address in this file, lower-cased."""
        hosts: set[str] = set(self.public_ips) | set(self.public_resolvers) | set(self.dns_names)
        hosts.add(self.traceroute_target)
        for url in [c.url for c in self.connectivity_checks] + self.https_urls + self.clock_urls:
            host = urlsplit(url).hostname
            if host:
                hosts.add(host)
        return frozenset(h.lower() for h in hosts)

    def well_known_ips(self) -> frozenset[str]:
        """Public addresses from this file: not personal data, so redaction leaves them readable."""
        out = set()
        for h in self.allowed_hosts():
            try:
                ipaddress.ip_address(h)
            except ValueError:
                continue
            out.add(h)
        return frozenset(out)


def load_endpoints(path: Path | None = None) -> Endpoints:
    if path is None:
        env = os.environ.get("DIAGNOSE_ENDPOINTS")
        path = Path(env) if env else config_dir() / "endpoints.yaml"
    return _load(path.resolve())


@lru_cache(maxsize=8)
def _load(path: Path) -> Endpoints:
    with path.open(encoding="utf-8") as fh:
        return Endpoints.model_validate(yaml.safe_load(fh))

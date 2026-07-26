from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

METADATA_HOSTS = {"metadata", "metadata.google.internal"}
METADATA_IPS = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("100.100.100.200"),
}


@dataclass(frozen=True)
class NetworkDecision:
    allowed: bool
    reason: str
    url: str
    host: str = ""
    port: int | None = None
    resolved_ips: tuple[str, ...] = ()
    matched_allowlist: str = ""
    private_exception: bool = False

    def to_dict(self) -> dict:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "url": self.url,
            "host": self.host,
            "port": self.port,
            "resolved_ips": list(self.resolved_ips),
            "matched_allowlist": self.matched_allowlist,
            "private_exception": self.private_exception,
        }


class NetworkPolicy:
    """Fail-closed network policy for future external tools/connectors."""

    def __init__(
        self,
        *,
        allowed_base_urls: tuple[str, ...] = (),
        allow_private_hosts: tuple[str, ...] = (),
        block_private_networks: bool = True,
        block_localhost: bool = True,
        block_metadata: bool = True,
        resolve_dns: bool = True,
    ):
        self.allowed_base_urls = tuple(item for item in allowed_base_urls if item)
        self.allow_private_hosts = tuple(_host_key(item) for item in allow_private_hosts if _host_key(item))
        self.block_private_networks = block_private_networks
        self.block_localhost = block_localhost
        self.block_metadata = block_metadata
        self.resolve_dns = resolve_dns

    def validate_url(self, url: str) -> NetworkDecision:
        parsed = urlparse(str(url or ""))
        if parsed.scheme not in {"http", "https"}:
            return _deny("unsupported_scheme", url)
        if not parsed.hostname:
            return _deny("missing_host", url)
        host = parsed.hostname.lower().rstrip(".")
        port = parsed.port
        origin = _origin(url)
        matched = _match_origin(origin, self.allowed_base_urls)
        if not matched:
            return NetworkDecision(False, "endpoint_not_allowlisted", _safe_url(url), host=host, port=port)

        host_private_exception = host in self.allow_private_hosts or _host_port_key(host, port) in self.allow_private_hosts
        if self.block_metadata and _is_metadata_host(host):
            return NetworkDecision(
                False,
                "metadata_endpoint_blocked",
                _safe_url(url),
                host=host,
                port=port,
                matched_allowlist=matched,
                private_exception=host_private_exception,
            )
        if self.block_localhost and _is_localhost_name(host) and not host_private_exception:
            return NetworkDecision(
                False,
                "localhost_blocked",
                _safe_url(url),
                host=host,
                port=port,
                matched_allowlist=matched,
            )

        literal = _ip_literal(host)
        if literal is not None:
            return self._decision_for_ips(
                url,
                host,
                port,
                (literal,),
                matched_allowlist=matched,
                private_exception=host_private_exception,
            )

        if not self.resolve_dns:
            return NetworkDecision(
                True,
                "allowed",
                _safe_url(url),
                host=host,
                port=port,
                matched_allowlist=matched,
                private_exception=host_private_exception,
            )

        try:
            resolved = tuple(sorted({_addr_to_ip(item[4][0]) for item in socket.getaddrinfo(host, port or _default_port(parsed.scheme), type=socket.SOCK_STREAM)}))
        except socket.gaierror:
            return NetworkDecision(False, "dns_resolution_failed", _safe_url(url), host=host, port=port, matched_allowlist=matched)
        return self._decision_for_ips(
            url,
            host,
            port,
            resolved,
            matched_allowlist=matched,
            private_exception=host_private_exception,
        )

    def validate_redirect_chain(self, start_url: str, locations: tuple[str, ...] | list[str]) -> NetworkDecision:
        current = start_url
        first = self.validate_url(current)
        if not first.allowed:
            return first
        for location in locations:
            current = urljoin(current, str(location or ""))
            decision = self.validate_url(current)
            if not decision.allowed:
                return NetworkDecision(
                    False,
                    f"redirect_{decision.reason}",
                    decision.url,
                    host=decision.host,
                    port=decision.port,
                    resolved_ips=decision.resolved_ips,
                    matched_allowlist=decision.matched_allowlist,
                    private_exception=decision.private_exception,
                )
        return NetworkDecision(True, "allowed", _safe_url(current), host=urlparse(current).hostname or "")

    def _decision_for_ips(
        self,
        url: str,
        host: str,
        port: int | None,
        ips: tuple[ipaddress._BaseAddress, ...],
        *,
        matched_allowlist: str,
        private_exception: bool,
    ) -> NetworkDecision:
        ip_labels = tuple(str(ip) for ip in ips)
        if self.block_metadata and any(ip in METADATA_IPS for ip in ips):
            return NetworkDecision(False, "metadata_endpoint_blocked", _safe_url(url), host=host, port=port, resolved_ips=ip_labels, matched_allowlist=matched_allowlist, private_exception=private_exception)
        if self.block_localhost and any(ip.is_loopback for ip in ips) and not private_exception:
            return NetworkDecision(False, "localhost_blocked", _safe_url(url), host=host, port=port, resolved_ips=ip_labels, matched_allowlist=matched_allowlist)
        if self.block_private_networks and any(_is_private_like(ip) for ip in ips) and not private_exception:
            return NetworkDecision(False, "private_network_blocked", _safe_url(url), host=host, port=port, resolved_ips=ip_labels, matched_allowlist=matched_allowlist)
        return NetworkDecision(True, "allowed", _safe_url(url), host=host, port=port, resolved_ips=ip_labels, matched_allowlist=matched_allowlist, private_exception=private_exception)


def _deny(reason: str, url: str) -> NetworkDecision:
    return NetworkDecision(False, reason, _safe_url(url))


def _origin(url: str) -> str:
    parsed = urlparse(str(url or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc.lower()}".rstrip("/")


def _match_origin(origin: str, allowlist: tuple[str, ...]) -> str:
    normalized = {_origin(item): item for item in allowlist if _origin(item)}
    return normalized.get(origin, "")


def _host_key(value: str) -> str:
    text = str(value or "").strip().lower().rstrip("/")
    if not text:
        return ""
    parsed = urlparse(text if "://" in text else f"http://{text}")
    host = (parsed.hostname or text).lower().rstrip(".")
    if parsed.port is not None:
        return _host_port_key(host, parsed.port)
    return host


def _host_port_key(host: str, port: int | None) -> str:
    return f"{host}:{port}" if port is not None else host


def _is_metadata_host(host: str) -> bool:
    return host.lower().rstrip(".") in METADATA_HOSTS


def _is_localhost_name(host: str) -> bool:
    return host.lower().rstrip(".") in {"localhost", "localhost.localdomain"}


def _ip_literal(host: str) -> ipaddress._BaseAddress | None:
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def _addr_to_ip(value: str) -> ipaddress._BaseAddress:
    return ipaddress.ip_address(value)


def _default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80


def _is_private_like(ip: ipaddress._BaseAddress) -> bool:
    return any(
        (
            ip.is_private,
            ip.is_loopback,
            ip.is_link_local,
            ip.is_multicast,
            ip.is_reserved,
            ip.is_unspecified,
        )
    )


def _safe_url(url: str) -> str:
    parsed = urlparse(str(url or ""))
    if not parsed.scheme or not parsed.netloc:
        return str(url or "")[:200]
    return parsed._replace(params="", query="", fragment="").geturl()[:300]

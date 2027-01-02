"""SSRF protection and IP allowlist utilities for outbound HTTP requests."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import requests

from windows_mcp.infrastructure.allowlist import (
    IPAllowlistMiddleware as IPAllowlistMiddleware,
    parse_ip_allowlist as parse_ip_allowlist,
)
from windows_mcp.infrastructure._pinned_http import _PinnedIPAdapter as _PinnedIPAdapter


_FAKE_IP_DNS_RANGES = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("2001:2::/48"),
)


def _is_private_target(ip: ipaddress._BaseAddress) -> bool:
    return any((
        ip.is_private,
        ip.is_loopback,
        ip.is_link_local,
        ip.is_multicast,
        ip.is_reserved,
        ip.is_unspecified,
        # Carrier-grade NAT (100.64.0.0/10) is not "private" to ipaddress. It
        # holds Tailscale hosts and the Alibaba Cloud metadata service.
        not ip.is_global,
    ))


def _is_fake_ip_dns_answer(ip: ipaddress._BaseAddress) -> bool:
    """Whether an address is from a benchmarking range commonly used for Fake-IP DNS."""
    return any(ip in network for network in _FAKE_IP_DNS_RANGES)


def validate_url(url: str, *, allow_private: bool = False) -> str | None:
    """Raise ValueError if the URL is unsafe to fetch (SSRF protection).

    Blocks non-http/https schemes, credential-embedded URLs, and hostnames
    that resolve to private, loopback, link-local, multicast, reserved,
    unspecified, or other non-global addresses (such as carrier-grade NAT).
    Pass allow_private=True to skip the address check.

    Returns the address the caller must connect to, or None when no lookup
    was performed. Resolving the hostname a second time at connect would
    reopen the gap this check closes: a DNS record that flips to a private
    address right afterwards would never be seen here.
    """
    try:
        parsed = urlparse(url)
    except Exception as exc:
        raise ValueError(f"Invalid URL: {url}") from exc

    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"URL scheme '{parsed.scheme}' is not allowed; use http or https.")

    if not parsed.hostname:
        raise ValueError(f"URL has no hostname: {url}")

    if parsed.username or parsed.password:
        raise ValueError("URLs with embedded credentials are not allowed.")

    if allow_private:
        return None

    try:
        ipaddress.ip_address(parsed.hostname)
    except ValueError:
        hostname_is_ip_literal = False
    else:
        hostname_is_ip_literal = True

    try:
        addresses = [
            info[4][0]
            for info in socket.getaddrinfo(parsed.hostname, parsed.port, type=socket.SOCK_STREAM)
        ]
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname '{parsed.hostname}': {exc}") from exc

    for raw_addr in addresses:
        try:
            ip = ipaddress.ip_address(raw_addr)
        except ValueError:
            raise ValueError(f"Could not validate resolved address: {raw_addr}")
        if _is_private_target(ip):
            if not hostname_is_ip_literal and _is_fake_ip_dns_answer(ip):
                raise ValueError(
                    f"Hostname '{parsed.hostname}' resolved to {ip}, which is in a "
                    "benchmarking range commonly used by proxy or VPN Fake-IP DNS. "
                    "The address remains blocked by SSRF protection. Configure the "
                    "proxy/VPN to return the hostname's real public address or exclude "
                    "this hostname from Fake-IP mode."
                )
            raise ValueError(
                f"Private, loopback, link-local, multicast, and reserved addresses are blocked: {ip}"
            )

    return addresses[0]


def safe_get(url: str, *, timeout: float = 10) -> requests.Response:
    """Fetch a URL with SSRF protection, without following redirects.

    Redirects are deliberately left to the caller so that every hop goes
    through validate_url() before it is fetched. Proxied requests bypass the
    pin — requests builds those pools separately — because the connection
    then terminates at the proxy rather than at the validated host.
    """
    pinned_ip = validate_url(url)
    session = requests.Session()
    if pinned_ip:
        adapter = _PinnedIPAdapter(pinned_ip)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
    try:
        return session.get(url, timeout=timeout, allow_redirects=False)
    finally:
        session.close()

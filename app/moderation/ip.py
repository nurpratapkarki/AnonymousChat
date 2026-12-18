from __future__ import annotations

import ipaddress
from collections.abc import Mapping, Sequence


def canonicalize_ip(value: str) -> str:
    """Return canonical IPv4/IPv6; IPv4-mapped IPv6 shares the IPv4 bucket."""

    try:
        address = ipaddress.ip_address(value.strip())
    except (ValueError, AttributeError) as exc:
        raise ValueError("invalid IP address") from exc
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return str(address)


def _trusted_networks(values: Sequence[str]) -> tuple[ipaddress._BaseNetwork, ...]:
    networks: list[ipaddress._BaseNetwork] = []
    for value in values:
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError:
            # Invalid deployment settings never broaden proxy trust.
            continue
    return tuple(networks)


def resolve_client_ip(
    peer_ip: str,
    headers: Mapping[str, str] | None = None,
    trusted_proxy_networks: Sequence[str] = (),
) -> str:
    """Resolve client IP, trusting X-Forwarded-For only from known proxies."""

    peer = canonicalize_ip(peer_ip)
    networks = _trusted_networks(trusted_proxy_networks)
    if not networks or not any(ipaddress.ip_address(peer) in network for network in networks):
        return peer
    forwarded = next(
        (value for key, value in (headers or {}).items() if key.casefold() == "x-forwarded-for"),
        None,
    )
    if not forwarded:
        return peer
    values = [part.strip() for part in forwarded.split(",")]
    if not values or any(not value for value in values):
        raise ValueError("invalid forwarded address")
    addresses = [canonicalize_ip(value) for value in values]
    # Work backwards through explicitly trusted proxy hops.
    for address in reversed(addresses):
        if not any(ipaddress.ip_address(address) in network for network in networks):
            return address
    return addresses[0]

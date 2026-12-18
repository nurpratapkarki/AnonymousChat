from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
from collections.abc import Mapping, Sequence

Network = ipaddress.IPv4Network | ipaddress.IPv6Network


def canonicalize_ip(value: str) -> str:
    """Return canonical IPv4/IPv6; IPv4-mapped IPv6 shares the IPv4 bucket."""

    try:
        address = ipaddress.ip_address(value.strip())
    except (ValueError, AttributeError) as exc:
        raise ValueError("invalid IP address") from exc
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return str(address)


def _trusted_networks(values: Sequence[str]) -> tuple[Network, ...]:
    networks: list[Network] = []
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


# ---------------------------------------------------------------
# Privacy-friendly keys: only hashes are ever stored
# ---------------------------------------------------------------


def _master_secret() -> bytes:
    secret = os.environ.get("BAN_SECRET")
    if not secret:
        raise RuntimeError("Set the BAN_SECRET environment variable before starting the app.")
    return secret.encode()


def validate_ban_secret() -> None:
    _master_secret()


def ban_network(ip: str) -> str:
    """IPv4 stays as is. IPv6 is cut down to its /64, which is roughly one home."""
    address = ipaddress.ip_address(canonicalize_ip(ip))
    if address.version == 6:
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


def _hash(key: bytes, kind: str, value: str) -> str:
    return hmac.new(key, f"{kind}:{value}".encode(), hashlib.sha256).hexdigest()


def ip_key(ip: str) -> str:
    """Hash of the user's network (IPv6 cut to /64). Safe to store."""
    return _hash(_master_secret(), "ip", ban_network(ip))


def device_key(device_id: str) -> str:
    """Hash of the browser's random device id. Safe to store."""
    return _hash(_master_secret(), "device", device_id)

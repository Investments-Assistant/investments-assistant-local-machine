"""Validate the home boundary. This file also runs in the offline bundle with stdlib only."""

import sys
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import ipaddress

PRIVATE = tuple(ipaddress.IPv4Network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def home_clients(address: str, value: str) -> list[ipaddress.IPv4Network]:
    """Only explicit private clients or small private subnets. No implicit Docker peers."""
    host = ipaddress.IPv4Address(address)
    if not any(host in network for network in PRIVATE):
        raise ValueError("Select a single private IPv4 address for HTTPS")
    clients = [ipaddress.IPv4Network(entry.strip()) for entry in value.split(",")]
    for client in clients:
        if client.prefixlen < 24 or not any(client.subnet_of(network) for network in PRIVATE):
            raise ValueError("Use private IPv4 devices or a trusted subnet of /24 or smaller")
    return clients


def nginx_allowlist(model: dict) -> str:
    """Consume the resolved Compose config over stdin so both boundaries use identical addresses."""
    services = model["services"]
    app = services["app"]["environment"]
    proxy = services["nginx"]
    host = app.get("HOME_LAN_ADDRESS")
    ports = proxy["ports"]
    peer = proxy["networks"]["internal"]["ipv4_address"]
    ipam = model["networks"]["internal"]["ipam"]["config"][0]
    subnet = ipaddress.IPv4Network(ipam["subnet"])
    pool = ipaddress.IPv4Network(ipam.get("ip_range", ipam["subnet"]))
    if not pool.subnet_of(subnet):
        raise ValueError("LOCAL_DOCKER_IP_RANGE must be inside LOCAL_DOCKER_SUBNET")
    for address in (ipam["gateway"], peer):
        ip = ipaddress.IPv4Address(address)
        if ip not in subnet or ip in pool:
            raise ValueError("Keep the gateway and Nginx inside LOCAL_DOCKER_SUBNET and outside LOCAL_DOCKER_IP_RANGE")
    if app["TRUSTED_PROXY_IPS"] != f"{peer}/32" or app["TRUST_PROXY_HEADERS"] != "true":
        raise ValueError("Only the Nginx peer may supply the client IP")
    if any(port["host_ip"] != (host or "127.0.0.1") for port in ports):
        raise ValueError("Unexpected Nginx binding")
    if host:
        clients = home_clients(host, app["ALLOWED_IPS"])
        if len(ports) != 1 or ports[0]["target"] != 443 or ports[0]["published"] != "8443":
            raise ValueError("LAN access requires HTTPS only on 8443")
        for network in model["networks"].values():
            bridge = ipaddress.IPv4Network(network["ipam"]["config"][0]["subnet"])
            if any(client.overlaps(bridge) for client in clients):
                raise ValueError("Home clients cannot share Docker bridge ranges")
    else:
        networks = model["networks"]
        gateway = networks.get("ingress", networks["internal"])["ipam"]["config"][0]["gateway"]
        if app["ALLOWED_IPS"] != f"127.0.0.1/32,{gateway}/32":
            raise ValueError("Loopback requires only the exact ingress gateway")
        clients = [ipaddress.IPv4Network(item) for item in app["ALLOWED_IPS"].split(",")]
    return "".join(f"allow {client};\n" for client in clients) + "deny all;\n"


def trusted_proxy(request, settings) -> bool:
    if settings.trust_proxy_headers is not True or not request.client:
        return False
    configured = getattr(settings, "trusted_proxy_ips", "")
    if not isinstance(configured, str):
        return False
    try:
        peer = ipaddress.ip_address(request.client.host)
        networks = [ipaddress.ip_network(value.strip()) for value in configured.split(",") if value.strip()]
        return any(network.num_addresses == 1 and peer in network for network in networks)
    except ValueError:
        return False


if __name__ == "__main__":
    rules = nginx_allowlist(json.load(sys.stdin))
    destination = Path(sys.argv[1])
    with NamedTemporaryFile("w", dir=destination.parent, delete=False) as temp:
        temp.write(rules)
    Path(temp.name).replace(destination)

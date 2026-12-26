"""Exercise the resolved ingress policy and byte accounting without opening sockets."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src import config
from src.news import http, traffic
from src.web.network import nginx_allowlist

pytestmark = pytest.mark.unit


@pytest.fixture
def model():
    gateway = "172.30.80.1"
    proxy = "172.30.80.3"
    env = dict(TRUSTED_PROXY_IPS=proxy + "/32", TRUST_PROXY_HEADERS="true", ALLOWED_IPS=f"127.0.0.1/32,{gateway}/32")
    nginx = dict(networks=dict(internal=dict(ipv4_address=proxy)), ports=[dict(host_ip="127.0.0.1")])
    bridge = dict(ipam=dict(config=[dict(subnet="172.30.80.0/24", gateway=gateway, ip_range="172.30.80.128/25")]))
    return dict(services=dict(app=dict(environment=env), nginx=nginx), networks=dict(internal=bridge))


@pytest.mark.parametrize("pool", [None, "172.30.80.2/31", "172.30.81.128/25"])
def test_dynamic_pool_cannot_claim_nginx_or_leave_bridge(model, pool):
    ipam = model["networks"]["internal"]["ipam"]["config"][0]
    if pool is None:
        del ipam["ip_range"]
    else:
        ipam["ip_range"] = pool
    with pytest.raises(ValueError, match="LOCAL_DOCKER_IP_RANGE"):
        nginx_allowlist(model)


def test_loopback_rejects_an_extra_client_or_broader_proxy(model):
    assert nginx_allowlist(model) == "allow 127.0.0.1/32;\nallow 172.30.80.1/32;\ndeny all;\n"
    env = model["services"]["app"]["environment"]
    env["ALLOWED_IPS"] += ",192.168.10.11"
    with pytest.raises(ValueError, match="exact ingress gateway"):
        nginx_allowlist(model)
    env["TRUSTED_PROXY_IPS"] = "172.30.80.0/24"
    with pytest.raises(ValueError, match="Nginx peer"):
        nginx_allowlist(model)


def test_device_rule_requires_bound_https_and_separate_bridge(model):
    env = model["services"]["app"]["environment"]
    env.update(HOME_LAN_ADDRESS="192.168.10.10", ALLOWED_IPS="192.168.10.11")
    with pytest.raises(ValueError, match="binding"):
        nginx_allowlist(model)
    port = model["services"]["nginx"]["ports"][0]
    port.update(host_ip=env["HOME_LAN_ADDRESS"], target=80, published="8080")
    with pytest.raises(ValueError, match="HTTPS"):
        nginx_allowlist(model)
    port.update(target=443, published="8443")
    assert nginx_allowlist(model) == "allow 192.168.10.11/32;\ndeny all;\n"
    env["ALLOWED_IPS"] = "172.30.80.8"
    with pytest.raises(ValueError, match="Docker bridge"):
        nginx_allowlist(model)


@pytest.fixture
def response(monkeypatch):
    cfg = SimpleNamespace(offline=False, measured_wan_mbps=None)
    monkeypatch.setattr(traffic, "settings", cfg)
    monkeypatch.setattr(config, "settings", cfg)
    monkeypatch.setattr(traffic, "disk_status", lambda: {"paused": False})
    monkeypatch.setattr(traffic, "household", traffic.PullBudget())
    connection = Mock()
    monkeypatch.setattr(http, "PinnedHTTPSConnection", Mock(return_value=connection))
    reply = connection.getresponse.return_value
    reply.getheaders.return_value = []
    reply.status = 200
    return reply


def test_charges_oversize_and_interrupted_responses(response):
    response.read.side_effect = [b"1234"]
    with pytest.raises(http.PublicFetchError, match="PUBLIC_RESPONSE_TOO_LARGE"):
        http.fetch_public("https://data.sec.gov/fixture", max_bytes=3)
    response.read.side_effect = [b"12", OSError()]
    with pytest.raises(http.PublicFetchError, match="PUBLIC_FETCH_UNAVAILABLE"):
        http.fetch_public("https://wire.invalid/feed")
    status = traffic.household.status()
    assert status["active"] == 0
    assert status["received"] == {"sec": 4, "public": 2}
    assert status["reserved_or_used"] == 6


def test_redirect_cannot_continue_after_permission_revocation(response):
    response.status = 302

    def revoke():
        config.settings.offline = True
        return [("Location", "/second")]

    response.getheaders.side_effect = revoke
    with pytest.raises(http.PublicFetchError, match="OFFLINE"):
        http.fetch_public("https://wire.invalid/first")
    http.PinnedHTTPSConnection.assert_called_once()
    http.PinnedHTTPSConnection.return_value.close.assert_called_once()
    response.read.assert_not_called()
    assert traffic.household.status()["reserved_or_used"] == 0

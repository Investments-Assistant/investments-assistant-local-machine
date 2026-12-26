"""Use the production router and real IP controls without a network or developer credentials."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.web import routes
from src.config import Settings
from src.web.network import home_clients
from src.web.home_health import home_health

pytestmark = pytest.mark.unit
CLIENT = "192.168.50.12"
PROXY = "172.30.80.3"
TOKEN = "fixture-controller-" + "7" * 32


@pytest.fixture
def production(monkeypatch):
    monkeypatch.delenv("AUTH_ALLOW_SIGNUP", raising=False)
    cfg = Settings(
        _env_file=None,
        environment="production",
        auth_session_secret="fixture-secret",
        auth_password_hash="unused",
        home_lan_address="192.168.50.9",
        allowed_ips=CLIENT,
        trust_proxy_headers=True,
        trusted_proxy_ips=PROXY + "/32",
        home_health_token=TOKEN,
    )
    app = FastAPI()
    app.include_router(routes.router)
    with patch.object(routes, "settings", cfg), patch("src.web.auth.config.settings", cfg):
        yield lambda peer: TestClient(app, client=(peer, 12345), follow_redirects=False)


def test_login_offers_signup_when_enabled(production, monkeypatch):
    monkeypatch.setattr(routes.settings, "auth_allow_signup", True)
    assert 'href="/signup"' in production(CLIENT).get("/login").text


def test_approved_device_and_signup_closed(production):
    client = production(CLIENT)
    login = client.get("/login")
    assert login.status_code == 200
    assert 'href="/signup"' not in login.text
    assert client.get("/signup").status_code == 303
    assert client.post("/api/auth/register", json={}).status_code == 403
    assert client.get("/api/health").json() == {"status": "ok"}


@pytest.mark.parametrize("peer", ["192.168.50.13", "2001:db8::1", "172.30.80.4", "172.30.80.1"])
def test_unapproved_device_cannot_spoof_forwarded_identity(production, peer):
    client = production(peer)
    headers = {"X-Real-IP": CLIENT, "X-Forwarded-For": CLIENT, "Forwarded": f"for={CLIENT}"}
    assert client.get("/login", headers=headers).status_code == 403
    headers["Authorization"] = f"Bearer {TOKEN}"
    assert client.get("/api/home/health", headers=headers).status_code == 403


def test_proxy_requires_single_authoritative_header(production):
    proxy = production(PROXY)
    assert proxy.get("/login", headers={"X-Real-IP": CLIENT}).status_code == 200
    assert proxy.get("/login", headers={"X-Forwarded-For": CLIENT}).status_code == 403
    assert proxy.get("/login", headers=[("X-Real-IP", CLIENT)] * 2).status_code == 403
    forged = {"X-Forwarded-For": CLIENT, "X-Real-IP": "192.168.50.13"}
    assert proxy.get("/login", headers=forged).status_code == 403
    routes.settings.trusted_proxy_ips = "172.30.80.0/24"
    assert proxy.get("/login", headers={"X-Real-IP": CLIENT}).status_code == 403


@pytest.mark.parametrize(
    "value",
    ["", "127.0.0.1", "::1", "2001:db8::1", "0.0.0.0/0", "172.16.0.0/12", "8.8.8.8", "192.168.1.1; allow all"],
)
def test_wide_non_private_and_invalid_trust_rejected(value):
    with pytest.raises(ValueError):
        home_clients(CLIENT, value)
    with pytest.raises(ValueError):
        home_clients(value, CLIENT)


def test_private_subnet_requires_boundary_address():
    assert list(map(str, home_clients(CLIENT, "192.168.50.0/24,10.0.0.1"))) == ["192.168.50.0/24", "10.0.0.1/32"]
    with pytest.raises(ValueError):
        home_clients(CLIENT, "192.168.50.1/24")


def test_controller_credential_is_dedicated_and_sufficiently_long():
    for token in ("short", TOKEN, "unsafe\n" * 10):
        with pytest.raises(ValueError):
            Settings(_env_file=None, home_health_token=token, mcp_auth_token=TOKEN)


def test_controller_token_only_grants_health_and_is_optional(production, mock_db_session):
    client = production(CLIENT)
    endpoint = "/api/home/health"
    headers = {"Authorization": f"Bearer {TOKEN}"}
    assert client.get(endpoint).status_code == 403
    assert client.get(endpoint, headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert client.get(endpoint, headers=list(headers.items()) * 2).status_code == 403
    assert client.get("/api/authority", headers=headers).status_code == 401
    assert client.post("/api/safety/kill-switch", headers=headers).status_code == 401
    with patch.object(routes, "async_session", return_value=mock_db_session):
        mock_db_session.execute.return_value = MagicMock()
        mock_db_session.execute.return_value.one.return_value = (datetime.now(UTC), None, None, None)
        response = client.get(endpoint, headers=headers)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert set(response.json()) == {"last_heartbeat", "feed_age_seconds", "model_available", "degraded"}
        assert response.json()["degraded"] is True
        mock_db_session.execute.side_effect = TimeoutError("private detail")
        failed = client.get(endpoint, headers=headers)
        assert failed.status_code == 503 and failed.json() == {"degraded": True}
    routes.settings.home_health_token = ""
    assert client.get(endpoint, headers=headers).status_code == 404


@pytest.mark.parametrize(
    "beat_age,due_in,model,degraded",
    [(60, 20, True, False), (400, 20, True, True), (60, -400, True, True), (60, 20, False, True)],
)
async def test_controller_degraded_conditions(beat_age, due_in, model, degraded):
    now = datetime.now(UTC)
    heartbeat = now - timedelta(seconds=beat_age)
    query = MagicMock()
    query.one.return_value = (now, heartbeat, now - timedelta(seconds=30), now + timedelta(seconds=due_in))
    session = AsyncMock()
    session.execute.return_value = query
    assert await home_health(session, model) == {
        "last_heartbeat": heartbeat.isoformat(),
        "feed_age_seconds": 30,
        "model_available": model,
        "degraded": degraded,
    }


def test_missing_model_keeps_readiness_open_but_schema_failure_does_not(production, mock_db_session):
    client = production(CLIENT)
    with (
        patch.object(routes, "async_session", return_value=mock_db_session),
        patch("src.agent.clients.llama_cpp_client.model_status", return_value={"loaded": False}),
    ):
        mock_db_session.scalar.return_value = "0022_quote_expiry"
        ready = client.get("/api/ready")
        assert ready.status_code == 200
        assert ready.json()["status"] == "degraded"
        assert ready.json()["checks"] == {"database": True, "model": False}
        mock_db_session.scalar.return_value = "old_revision"
        assert client.get("/api/ready").status_code == 503
        mock_db_session.scalar.side_effect = TimeoutError()
        assert client.get("/api/ready").status_code == 503

"""Public shadow evidence never uses operator credentials, synthetic fills or future observations."""

from datetime import UTC, datetime, timedelta

import pytest

from scripts import shadow_observation as shadow
from src.events.resolve import classify, identities


@pytest.mark.parametrize(
    "target",
    [
        "",
        "postgresql+asyncpg://127.0.0.1/production",
        "postgresql+asyncpg://example.invalid/test_goal",
        "postgresql+asyncpg://127.0.0.1/test_goal?host=example.invalid",
    ],
)
def test_shadow_cannot_select_an_operator_database(monkeypatch, target):
    monkeypatch.setenv("TEST_DATABASE_URL", target)
    monkeypatch.setenv("TEST_DATABASE_DISPOSABLE_TOKEN", "synthetic")
    with pytest.raises(RuntimeError):
        shadow.isolated_environment()


def test_shadow_drops_private_configuration(monkeypatch):
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql+asyncpg://127.0.0.1/test_goal")
    monkeypatch.setenv("TEST_DATABASE_DISPOSABLE_TOKEN", "synthetic")
    monkeypatch.setenv("EVENT_BROKER_GRANTS_FILE", "never")
    monkeypatch.setenv("ALPACA_API_KEY", "never")
    settings = shadow.isolated_environment()
    assert settings["OFFLINE"] == "true"
    assert settings["TEST_DATABASE_URL"] == settings["DATABASE_URL"]
    assert "never" not in str(settings)


def test_shadow_cannot_simulate_execution_without_observations():
    received = datetime.now(UTC) - timedelta(seconds=5)
    title = "NVIDIA raises guidance"
    expected = classify(title)
    group, _, _ = identities(expected, {"title": title}, received)
    record = dict(
        revision_id="synthetic",
        headline=title,
        source="Techdirt",
        published_at=received.isoformat(),
        received_at=received.isoformat(),
        url="https://www.techdirt.com/synthetic",
        state="classified",
        event_id=group,
        verification=expected["verification"],
        alert_id="test",
    )
    packet = dict(profile=dict(symbols=["NVDA"], model="factual-only"), records=[record])
    result = shadow.replay(packet)
    assert result["alerts"] == result["abstentions"] == 1
    assert result["orders"] == result["fills"] == result["service_cost_eur"] == 0
    record["verification"] = "confirmed"
    with pytest.raises(RuntimeError, match="diverged"):
        shadow.replay(packet)
    record["received_at"] = (received - timedelta(days=31)).isoformat()
    with pytest.raises(RuntimeError, match="Expired"):
        shadow.replay(packet)

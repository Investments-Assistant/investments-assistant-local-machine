"""Synthetic paper authority, marks and observations. No files or gateway connections."""

from types import SimpleNamespace
from decimal import Decimal
from datetime import timedelta
from contextlib import nullcontext
from unittest.mock import Mock, AsyncMock

import pytest

from src.research import forward
from src.execution import event_ibkr, event_monitor, event_dispatch, event_authority
from src.execution.policy import PolicyDenied, digest
from tests.unit.event_broker_test import grant_values
from tests.unit.event_strategy_test import NOW, spec, quote


@pytest.mark.parametrize("case", ["missing", "hash", "owner", "metrics", "verdict", "match"])
def test_forward_evidence_must_match_operator_summary(case, monkeypatch, force_development_env):
    force_development_env.event_broker_grants_file = "fixture.json"
    summary = dict(
        version=event_authority.VERSION, sessions=60, net_return="1", costs="0", drawdown="2", evidence_sha256="a" * 64
    )
    grant = event_authority.Grant(**grant_values(forward=summary))
    owner = "another" if case == "owner" else grant.user_id
    journal = dict(plan=dict(symbol="NVDA", owner_hash=digest(owner)), sha256=("b" if case == "hash" else "a") * 64)
    read = Mock(return_value=journal, side_effect=FileNotFoundError if case == "missing" else None)
    monkeypatch.setattr(forward, "read", read)
    verdict = "INSUFFICIENT" if case == "verdict" else "REVIEW ONLY"
    metrics = dict(summary, costs="1") if case == "metrics" else summary
    monkeypatch.setattr(forward, "report", Mock(return_value=dict(verdict=verdict, forward=metrics)))
    assert event_authority._verified_forward_symbol(grant) == ("NVDA" if case == "match" else None)
    assert read.call_args.args == ("fixture.json.forward.jsonl",)


@pytest.mark.parametrize(
    ("case", "reason"),
    [("cash", "AUTHORITY_CHANGED"), ("binding", "AUTHORITY_CHANGED"), ("stale", "STALE_QUOTE"), ("fresh", None)],
)
async def test_recheck_prepared_paper_order(case, reason, monkeypatch):
    limits = spec(environment="paper", account_id="abc")
    broker = SimpleNamespace(config={}, grant=event_authority.Grant(**grant_values()))
    binding = "changed" if case == "binding" else "original"
    monkeypatch.setattr(event_dispatch, "permission", AsyncMock(return_value=(broker.config, binding, broker.grant)))
    market = quote(venue="SMART", feed="IBKR", manual=False, entitled=True)
    prepared = event_dispatch._Prepared(broker, "original", Decimal(1000), {}, Decimal(1000), {}, {"NVDA": market})
    now = NOW + timedelta(seconds=31) if case == "stale" else NOW
    cash = Decimal(999) if case == "cash" else prepared.cash
    with pytest.raises(PolicyDenied, match=reason) if reason else nullcontext():
        await event_dispatch._recheck(None, "fixture", None, limits, prepared, cash, {}, now)


@pytest.mark.parametrize("reason", ["MARKET_CLOSED", "BALANCE_DISCREPANCY"])
async def test_external_mark_requires_open_session_and_matching_holdings(reason, monkeypatch):
    sessions = SimpleNamespace(begin=lambda: nullcontext(None))
    monkeypatch.setattr(event_monitor, "locked_user", AsyncMock(return_value=SimpleNamespace(id="fixture")))
    monkeypatch.setattr(event_monitor, "current", AsyncMock(return_value=SimpleNamespace(id="mandate")))
    monkeypatch.setattr(event_monitor, "ledger", AsyncMock(return_value=([], Decimal(900), {"NVDA": Decimal(1)})))
    monkeypatch.setattr(event_monitor, "_check_external", AsyncMock(return_value=({}, "binding", None)))
    monkeypatch.setattr(event_ibkr, "_regular", lambda now: reason != "MARKET_CLOSED")
    broker = SimpleNamespace(snapshot=AsyncMock(return_value=((None, None, {}), [])), quote=AsyncMock())
    gateway = Mock(return_value=nullcontext(broker))
    monkeypatch.setattr(event_ibkr, "open_gateway", gateway)
    with pytest.raises(PolicyDenied, match=reason):
        await event_monitor._sample(sessions, "fixture", "mandate")
    assert gateway.call_count == (0 if reason == "MARKET_CLOSED" else 1)
    broker.quote.assert_not_awaited()

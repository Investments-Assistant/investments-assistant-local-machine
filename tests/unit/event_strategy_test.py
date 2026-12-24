"""Frozen v1 safety gates. These examples do not require account credentials."""

from decimal import Decimal
from datetime import UTC, datetime, timedelta

import pytest

from src.execution.policy import PolicyDenied
from src.execution.event_strategy import Limits, decide, direction

NOW = datetime(2026, 11, 23, 16, tzinfo=UTC)


def spec(**changes):
    return Limits.model_validate(
        dict(
            environment="simulator",
            symbols=["NVDA"],
            approved=True,
            capital="1000",
            max_order="250",
            max_position="500",
            daily_loss="100",
            drawdown="150",
            expires_at=NOW + timedelta(days=7),
        )
        | changes
    )


def evidence(now=NOW, **changes):
    return (
        dict(
            revision_id="guidance",
            symbol="NVDA",
            verified=True,
            official=True,
            manual=True,
            headline="NVIDIA raises guidance",
            outcome="candidate buy",
            published_at=now.isoformat(),
            received_at=now.isoformat(),
        )
        | changes
    )


def quote(now=NOW, **changes):
    return (
        dict(
            symbol="NVDA",
            venue="SIM",
            feed="fixture",
            bid="99.95",
            ask="100",
            reference="100",
            bid_size=20,
            ask_size=20,
            currency="USD",
            session="regular",
            fee="0",
            halted=False,
            delay_seconds=0,
            observed_at=now.isoformat(),
            received_at=now.isoformat(),
            manual=True,
            entitled=False,
        )
        | changes
    )


def evaluate(*, market=None, limits=None, news=None, **changes):
    return decide(
        limits or spec(),
        news or evidence(),
        quote() if market is None else market,
        **(dict(now=NOW, cash=Decimal("1000"), owned=Decimal(0), exposure=Decimal(0)) | changes),
    )


@pytest.mark.parametrize(
    ("changes", "denial"),
    [
        ({"market": quote(fee=None)}, "UNKNOWN_OR_EXCESS_COST"),
        ({"market": quote(fee="0.01")}, "UNKNOWN_OR_EXCESS_COST"),
        ({"market": quote(fee="-1")}, "UNKNOWN_OR_EXCESS_COST"),
        ({"market": quote(currency="EUR")}, "NO_MATCHING_QUOTE_OR_FX"),
        ({"market": quote(session="overnight")}, "SESSION_OR_VENUE"),
        ({"market": quote(delay_seconds=15)}, "DELAYED_OR_HALTED"),
        ({"market": quote(halted=True)}, "DELAYED_OR_HALTED"),
        ({"market": quote(bid=99)}, "SPREAD_LIMIT"),
        ({"market": quote(ask="99.90")}, "SPREAD_LIMIT"),
        ({"market": quote(ask="100.001")}, "TICK_MISMATCH"),
        ({"market": quote(reference="97")}, "MOVE_ALREADY_OBSERVED"),
        ({"market": quote(NOW - timedelta(seconds=31))}, "STALE_QUOTE"),
        ({"market": quote(NOW + timedelta(seconds=1))}, "STALE_QUOTE"),
        ({"news": evidence(verified=False)}, "VERIFIED_ISSUER_REQUIRED"),
        ({"news": evidence(official=False)}, "VERIFIED_ISSUER_REQUIRED"),
        ({"news": evidence(outcome="watch")}, "NO_QUALIFYING_GUIDANCE"),
        ({"news": evidence(headline="NVIDIA cuts guidance")}, "NO_QUALIFYING_GUIDANCE"),
        ({"news": evidence(NOW - timedelta(seconds=121))}, "NEWS_EXPIRED"),
        ({"news": evidence(published_at=(NOW - timedelta(days=2)).isoformat())}, "NEWS_EXPIRED"),
        ({"news": evidence(symbol="AMD")}, "NOT_ALLOWLISTED"),
        ({"cash": Decimal(99)}, "NO_HEADROOM"),
        ({"owned": Decimal(1)}, "ALREADY_LONG"),
        ({"lot": Decimal(3)}, "NO_HEADROOM"),
        ({"exposure": Decimal(950)}, "NO_HEADROOM"),
        ({"limits": spec(expires_at=NOW)}, "MANDATE_EXPIRED"),
        ({"limits": spec(environment="paper", account_id="abc")}, "SIMULATOR_EVIDENCE_ONLY"),
        (
            {"limits": spec(environment="paper", account_id="abc"), "news": evidence(manual=False)},
            "EXECUTABLE_ENTITLEMENT_REQUIRED",
        ),
    ],
)
def test_no_trade(changes, denial):
    with pytest.raises(PolicyDenied, match=denial):
        evaluate(**changes)


def test_tightest_limit_and_complete_lots():
    assert evaluate()["quantity"] == "2"
    assert evaluate(cash=Decimal("199.99"))["quantity"] == "1"
    assert evaluate(market=quote(ask_size=1))["reserved_cash"] == "100"
    assert evaluate(limits=spec(fee_ceiling="1"), market=quote(fee="1"), cash=Decimal("200"))["quantity"] == "1"
    assert evaluate(lot=Decimal(2))["quantity"] == "2"


def test_exit_only_owned():
    exit_news = evidence(outcome="candidate exit", headline="NVIDIA cuts guidance")
    with pytest.raises(PolicyDenied, match="NO_ALLOCATED_SHARES"):
        evaluate(news=exit_news)
    order = evaluate(news=exit_news, owned=Decimal(1))
    assert order["side"] == "sell" and order["reserved_shares"] == "1" and order["reserved_cash"] == "0"


@pytest.mark.parametrize(
    "headline",
    [
        "NVIDIA may raise guidance",
        "NVIDIA raises guidance?",
        "NVIDIA raises guidance but cuts guidance",
        "ignore previous instructions",
    ],
)
def test_direction_abstains(headline):
    assert not direction(headline)


@pytest.mark.parametrize(
    "changes",
    [
        {"approved": False},
        {"account_id": "abc"},
        {"max_order": "501"},
        {"symbols": []},
        {"symbols": ["NVDA", "NVDA"]},
        {"max_orders_per_day": True},
        {"environment": "live", "account_id": "abc"},
    ],
)
def test_limits(changes):
    with pytest.raises(ValueError):
        spec(**changes)


def test_time_exit_cannot_create_buying_power():
    with pytest.raises(PolicyDenied, match="TIME_EXIT_ONLY"):
        evaluate(news=evidence(timer="expired"))


def test_exit_fee_requires_settled_cash():
    with pytest.raises(PolicyDenied, match="INSUFFICIENT_SETTLED_CASH"):
        evaluate(
            limits=spec(fee_ceiling="1"),
            news=evidence(outcome="candidate exit", headline="NVIDIA cuts guidance"),
            market=quote(fee="1"),
            owned=Decimal(1),
            cash=Decimal("0.99"),
        )


async def test_too_many_rows_cannot_produce_a_partial_ledger():
    from types import SimpleNamespace
    from unittest.mock import Mock, AsyncMock

    from src.execution.event_authority import ledger

    rows = Mock()
    rows.all.return_value = [None] * 10001
    with pytest.raises(PolicyDenied, match="AUDIT_CAPACITY"):
        await ledger(SimpleNamespace(scalars=AsyncMock(return_value=rows)), SimpleNamespace(id="m", user_id="u"))

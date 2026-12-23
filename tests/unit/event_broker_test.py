"""Denials and normalized callback matching. Never connect to a real gateway."""

import uuid
from types import SimpleNamespace as Record
from datetime import timedelta

import pytest

from src.execution.policy import PolicyDenied
from src.execution.event_ibkr import _snapshot, _preserve_halt_state
from src.execution.event_authority import Grant, require_grant
from src.execution.event_reconcile import match_receipts
from tests.unit.event_strategy_test import NOW, spec
from src.execution.broker_submission import begin_handoff


def grant_values(environment="paper", **changes):
    return (
        dict(
            user_id="fixture",
            account_id="abc",
            environment=environment,
            managed_account="DU0000" if environment == "paper" else "U0000",
            client_id=77,
            host="invalid",
            port=1,
            contract_ids={"NVDA": 123},
            write=True,
            cancel=True,
            free_api_smart_stream=True,
            guaranteed_order_fee="0",
            guarantee_basis="Synthetic test agreement",
            expires_at=NOW + timedelta(days=1),
        )
        | changes
    )


def broker_config(grant):
    return dict(
        environment=grant.environment,
        broker_account_id=grant.managed_account,
        client_id=grant.client_id,
        host=grant.host,
        port=grant.port,
        enabled=True,
        read_authorized=True,
    )


@pytest.mark.parametrize("environment", ["paper", "live"])
@pytest.mark.parametrize(
    ("changes", "config", "code"),
    [
        ({"write": False}, {}, "WRITE_PERMISSION_REQUIRED"),
        ({"guaranteed_order_fee": None}, {}, "UNKNOWN_OR_EXCESS_COST"),
        ({"guaranteed_order_fee": "0.01"}, {}, "UNKNOWN_OR_EXCESS_COST"),
        ({"free_api_smart_stream": False}, {}, "FREE_API_ENTITLEMENT_REQUIRED"),
        ({"contract_ids": {"AAPL": 456}}, {}, "UNAPPROVED_CONTRACT"),
        ({"expires_at": NOW}, {}, "BROKER_GRANT_EXPIRED"),
        ({}, {"broker_account_id": "DU987"}, "ACCOUNT_OR_ENVIRONMENT_MISMATCH"),
        ({}, {"client_id": 15}, "ACCOUNT_OR_ENVIRONMENT_MISMATCH"),
        ({}, {"environment": "unknown"}, "ACCOUNT_OR_ENVIRONMENT_MISMATCH"),
        ({"managed_account": "UNKNOWN"}, {}, "ACCOUNT_OR_ENVIRONMENT_MISMATCH"),
    ],
)
def test_external_grant_denials(environment, changes, config, code):
    limits = spec(environment=environment, account_id="abc", accept_forward=True, forward_hash="invalid")
    grant = Grant(**grant_values(environment, **changes))
    with pytest.raises(PolicyDenied, match=code):
        require_grant(grant, broker_config(grant) | config, limits, NOW)


def test_no_live_permission(force_development_env):
    force_development_env.live_trading_enabled = False
    grant = Grant(**grant_values("live"))
    with pytest.raises(PolicyDenied, match="LIVE_DISABLED"):
        require_grant(
            grant,
            broker_config(grant),
            spec(environment="live", account_id="abc", accept_forward=True, forward_hash="none"),
            NOW,
        )


def test_no_unapproved_cancel():
    grant = Grant(**grant_values(cancel=False))
    with pytest.raises(PolicyDenied, match="CANCEL_PERMISSION_REQUIRED"):
        require_grant(grant, broker_config(grant), spec(environment="paper", account_id="abc"), NOW, purpose="cancel")


def test_unknown_halt_remains_unknown():
    ticker = Record(halted=None)
    wrapper = Record(reqId2Ticker={1: ticker}, tickGeneric=lambda *_: setattr(ticker, "halted", 0))
    _preserve_halt_state(wrapper)
    wrapper.tickGeneric(1, 49, -1)
    assert ticker.halted == -1


def test_unverified_balances():
    grant = Grant(**grant_values())
    with pytest.raises(PolicyDenied, match="USD_CASH_UNAVAILABLE"):
        _snapshot([], [], grant)
    values = [Record(value="500", currency="USD", tag=key) for key in ("CashBalance", "SettledCash")]
    with pytest.raises(PolicyDenied, match="EXTERNAL_HOLDINGS_REQUIRE_REVIEW"):
        _snapshot(values, [Record(position=1, account="other", contract=None)], grant)


def make_intent():
    order = dict(quantity="2", limit="100", side="buy", fee="0", expires_at=(NOW + timedelta(seconds=30)).isoformat())
    request = dict(order=order, client_id=77, order_id=3, con_id=123)
    intent = Record(state="staged", attempt_id=None, permanent_id=None, request=request, request_sha256="hash")
    begin_handoff(intent, timeout_seconds=5)
    return intent


def fill(intent, **changes):
    attrs = (
        dict(
            clientId=77,
            orderId=3,
            acctNumber="DU0000",
            permId=9,
            execId="trade1.01",
            side="BOT",
            orderRef=uuid.UUID(intent.attempt_id).hex,
            price="100",
            shares=1,
        )
        | changes
    )
    return Record(
        execution=Record(**attrs),
        contract=Record(conId=123, currency="USD", secType="STK"),
        commissionReport=Record(commission=0, currency="USD", execId=attrs["execId"]),
    )


def trade(intent, status):
    return Record(
        order=Record(
            orderRef=uuid.UUID(intent.attempt_id).hex,
            permId=9,
            totalQuantity=2,
            account="DU0000",
            action="BUY",
            lmtPrice=100,
            orderType="LMT",
            clientId=77,
            orderId=3,
        ),
        contract=Record(conId=123),
        orderStatus=Record(status=status),
    )


def test_partial_cancel_and_late_fill():
    intent = make_intent()
    with pytest.raises(PolicyDenied, match="SUBMISSION_ALREADY_ATTEMPTED"):
        begin_handoff(intent, timeout_seconds=5)
    first = fill(intent)
    partial, _ = match_receipts("DU0000", intent, [], [trade(intent, "Submitted")], [], [first, first], NOW)
    assert partial["status"] == "partial" and len(partial["fills"]) == 1
    intent.permanent_id = partial["permanent_id"]
    cancel, _ = match_receipts("DU0000", intent, partial["fills"], [], [trade(intent, "Cancelled")], [first], NOW)
    assert cancel["status"] == "cancelled"
    later = fill(intent, execId="trade2.01")
    done, _ = match_receipts("DU0000", intent, cancel["fills"], [], [], [first, later], NOW)
    assert done["status"] == "filled" and len(done["fills"]) == 2


@pytest.mark.parametrize(("status", "result"), [("Inactive", "rejected"), ("ApiCancelled", "expired")])
def test_terminal_order(status, result):
    intent = make_intent()
    intent.permanent_id = "9"
    closed, _ = match_receipts("DU0000", intent, [], [], [trade(intent, status)], [], NOW + timedelta(minutes=1))
    assert closed["status"] == result


@pytest.mark.parametrize(
    "changes",
    [{"orderRef": "wrong"}, {"acctNumber": "other"}, {"side": "SLD"}, {"clientId": 1}, {"orderId": 4}, {"permId": 0}],
)
def test_conflicting_order_identity(changes):
    intent = make_intent()
    with pytest.raises(PolicyDenied):
        match_receipts("DU0000", intent, [], [], [], [fill(intent, **changes)], NOW)


def test_corrected_execution_requires_review():
    intent = make_intent()
    with pytest.raises(PolicyDenied, match="EXECUTION_REVISION_REVIEW"):
        match_receipts("DU0000", intent, [], [], [], [fill(intent), fill(intent, execId="trade1.02")], NOW)


def test_no_automatic_release():
    intent = make_intent()
    execution = fill(intent)
    execution.commissionReport.execId = ""
    result, _ = match_receipts("DU0000", intent, [], [], [], [execution], NOW)
    assert result["reason"] == "AWAITING_COMMISSION"
    bad, _ = match_receipts("DU0000", intent, [], [], [], [fill(intent, price=101)], NOW)
    assert bad["status"] == "review"
    foreign = trade(intent, "Submitted")
    foreign.order.orderRef = "manual"
    bad, _ = match_receipts("DU0000", intent, [], [foreign], [], [], NOW)
    assert bad["status"] == "review"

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
            fee_basis="contractual_all_in_ceiling",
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
    # A user-entered nonzero ceiling cannot override the deployment's zero-cost rule.
    limits = spec(
        environment=environment, account_id="abc", accept_forward=True, forward_hash="invalid", fee_ceiling="1"
    )
    grant = Grant(**grant_values(environment, **changes))
    with pytest.raises(PolicyDenied, match=code):
        require_grant(grant, broker_config(grant) | config, limits, NOW)


@pytest.mark.parametrize(("accepted", "reference"), [(False, "a" * 64), (True, None)])
def test_live_mandate_requires_explicit_forward_review(accepted, reference):
    with pytest.raises(ValueError, match="Review and accept"):
        spec(environment="live", account_id="abc", accept_forward=accepted, forward_hash=reference)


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


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"user_id": "other"}, "BROKER_GRANT_MISMATCH"),
        ({"fee_basis": "estimate"}, "BROKER_GRANT_INVALID"),
        ({"client_id": 0}, "BROKER_GRANT_INVALID"),
        ({"write": 1}, "BROKER_GRANT_INVALID"),
        ({"account_id": "other"}, "BROKER_GRANT_MISMATCH"),
    ],
)
def test_broker_manifest_denies_unsafe_grants(tmp_path, force_development_env, change, code):
    import json

    from src.execution.event_authority import load_grant

    path = tmp_path / "fixture.json"
    path.write_text(json.dumps(grant_values() | change, default=str))
    force_development_env.event_broker_grants_file = str(path)
    with pytest.raises(PolicyDenied, match=code):
        load_grant("fixture", "abc")


def test_grant_required(force_development_env):
    from src.execution.event_authority import load_grant

    force_development_env.event_broker_grants_file = ""
    with pytest.raises(PolicyDenied, match="BROKER_GRANT_REQUIRED"):
        load_grant("fixture", "abc")


def test_open_gateway_cannot_use_an_offline_session(force_development_env):
    import asyncio

    from src.execution.event_ibkr import open_gateway

    force_development_env.offline = True
    with pytest.raises(PolicyDenied, match="OFFLINE"):
        asyncio.run(open_gateway({}, None).__aenter__())


def test_forward_summary_is_versioned_and_marks_insufficient_evidence():
    from src.execution.event_authority import forward_summary

    grant = Grant(
        **grant_values(
            forward=dict(
                version="guidance-v1",
                sessions=15,
                net_return="-0.44",
                drawdown="1.50",
                costs="0.05",
                evidence_sha256="b" * 64,
            )
        )
    )
    assert forward_summary(grant)["status"] == "insufficient"
    assert forward_summary(grant)["net_return"] == "-0.44"


@pytest.mark.parametrize(
    ("cause", "error"), [("day", "DAILY_ORDER_FREQUENCY"), ("loss", "MARKED_LOSS_LIMIT"), ("clock", "CLOCK_REGRESSION")]
)
def test_marked_limits(cause, error):
    from src.execution.event_authority import mark_risk

    mandate = Record(risk={})
    limits = spec()
    mark_risk(mandate, limits, NOW, limits.capital, 0)
    with pytest.raises(PolicyDenied, match=error):
        mark_risk(
            mandate,
            limits,
            NOW - timedelta(seconds=cause == "clock"),
            limits.capital - 100 if cause == "loss" else limits.capital,
            limits.max_orders_per_day if cause == "day" else 0,
        )


@pytest.mark.parametrize("cause", ["symbols", "order", "loss"])
def test_global_limits(cause, force_development_env):
    from src.execution.event_authority import global_limits

    if cause == "symbols":
        force_development_env.auto_allowed_symbols_set = {"MSFT"}
    elif cause == "order":
        force_development_env.auto_max_trade_usd = 1
    else:
        force_development_env.auto_daily_loss_limit_usd = 1
    with pytest.raises(PolicyDenied, match="GLOBAL_CAP_EXCEEDED"):
        global_limits(spec())


@pytest.mark.parametrize(
    ("fee", "currency", "quantity", "reason"),
    [
        ("0.01", "USD", 1, "UNEXPECTED_BROKER_ACTIVITY"),
        ("0", "USD", 3, "UNEXPECTED_BROKER_ACTIVITY"),
        ("0", "EUR", 2, "AWAITING_COMMISSION"),
    ],
)
def test_overcharge_overfill_and_foreign_fee_keep_reservation(fee, currency, quantity, reason):
    intent = make_intent()
    execution = fill(intent, shares=quantity)
    execution.commissionReport.commission = fee
    execution.commissionReport.currency = currency
    result, _ = match_receipts("DU0000", intent, [], [], [], [execution], NOW)
    assert result["status"] in {"uncertain", "review"} and result["reason"] == reason


@pytest.mark.parametrize("fee", ["-1", "NaN", "Infinity"])
def test_negative_or_invalid_broker_commission(fee):
    intent = make_intent()
    execution = fill(intent)
    execution.commissionReport.commission = fee
    with pytest.raises(PolicyDenied, match="INVALID_COMMISSION"):
        match_receipts("DU0000", intent, [], [], [], [execution], NOW)


def test_completed_order_text_cannot_establish_broker_identity():
    intent = make_intent()
    close = trade(intent, "Cancelled")
    result, ticket = match_receipts("DU0000", intent, [], [], [close], [], NOW)
    assert not ticket and result["reason"] == "AWAITING_BROKER_EVIDENCE"
    intent.permanent_id = "10"
    with pytest.raises(PolicyDenied, match="PERMANENT_ID_CONFLICT"):
        match_receipts("DU0000", intent, [], [], [close], [], NOW)


@pytest.mark.parametrize(
    ("field", "value"),
    [("lmtPrice", 101), ("orderType", "MKT"), ("totalQuantity", 3), ("clientId", 72), ("account", "other")],
)
def test_open_order_must_match_approved_economics_and_owner(field, value):
    intent = make_intent()
    opened = trade(intent, "Submitted")
    setattr(opened.order, field, value)
    with pytest.raises(PolicyDenied, match="ORDER_IDENTITY_CONFLICT"):
        match_receipts("DU0000", intent, [], [opened], [], [], NOW)


def test_oversized_manifest_fails_even_with_valid_json(tmp_path, force_development_env):
    from src.execution.event_authority import load_grant

    path = tmp_path / "oversize.json"
    path.write_text(Grant(**grant_values()).model_dump_json().ljust(16385))
    force_development_env.event_broker_grants_file = str(path)
    with pytest.raises(PolicyDenied, match="BROKER_GRANT_INVALID"):
        load_grant("fixture", "abc")


@pytest.mark.parametrize(("offline", "reason"), [(True, "OFFLINE"), (False, "IBKR_DISABLED")])
async def test_permission_requires_online_enabled_adapter(force_development_env, offline, reason):
    from src.execution.event_authority import permission

    force_development_env.offline = offline
    force_development_env.ibkr_enabled = False
    with pytest.raises(PolicyDenied, match=reason):
        await permission(None, "fixture", spec(environment="paper", account_id="abc"), NOW)


async def test_gateway_serializes_sessions_and_releases_lock_after_failure(monkeypatch, force_development_env):
    from threading import Lock
    from unittest.mock import Mock, AsyncMock

    import ib_async

    from src.tools.brokers import ibkr
    from src.execution.event_ibkr import open_gateway

    grant = Grant(**grant_values())
    force_development_env.offline = False
    force_development_env.ibkr_enabled = True
    lock = Lock()
    sdk = Record(wrapper=Record(tickGeneric=Mock()), disconnect=Mock())
    connect = AsyncMock(side_effect=[ConnectionError(), None])
    monkeypatch.setattr(ibkr, "_connection_lock", lock)
    monkeypatch.setattr(ibkr, "_scope_owned_reads", Mock())
    monkeypatch.setattr(ibkr, "_connect_selected", connect)
    monkeypatch.setattr(ib_async, "IB", lambda: sdk)
    with pytest.raises(PolicyDenied, match="GATEWAY_UNAVAILABLE"):
        async with open_gateway(broker_config(grant), grant):
            pytest.fail("A failed connection cannot yield a gateway")
    assert not lock.locked() and sdk.disconnect.call_count == 1
    async with open_gateway(broker_config(grant), grant):
        with pytest.raises(PolicyDenied, match="GATEWAY_BUSY"):
            async with open_gateway(broker_config(grant), grant):
                pytest.fail("Sessions must be exclusive")
    assert not lock.locked() and sdk.disconnect.call_count == 2 and connect.await_count == 2


@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        ("closed", "MARKET_CLOSED"),
        ("permission", "FREE_API_ENTITLEMENT_REQUIRED"),
        ("ambiguous", "AMBIGUOUS_CONTRACT"),
        ("wrong_contract", "CONTRACT_MISMATCH"),
    ],
)
async def test_contract_qualification_precedes_data_requests(monkeypatch, force_development_env, cause, reason):
    from unittest.mock import Mock, AsyncMock

    from src.execution import event_ibkr

    force_development_env.offline = False
    grant = Grant(**grant_values(free_api_smart_stream=cause != "permission"))
    detail = Record(contract=Record(secType="STK", conId=987))
    sdk = Record(
        managedAccounts=lambda: [grant.managed_account],
        isConnected=lambda: True,
        reqContractDetailsAsync=AsyncMock(return_value=[detail, detail] if cause == "ambiguous" else [detail]),
        reqMktData=Mock(),
    )
    broker = event_ibkr._Gateway(sdk, broker_config(grant), grant)
    with pytest.raises(PolicyDenied, match=reason):
        if cause == "closed":
            monkeypatch.setattr(event_ibkr, "_regular", lambda _now: False)
            await broker.prepare("NVDA", {})
        else:
            await broker.quote("NVDA")
    sdk.reqMktData.assert_not_called()


def test_changed_forward_evidence_invalidates_prior_review():
    from src.execution.policy import digest
    from src.execution.event_strategy import VERSION
    from src.execution.event_authority import forward_summary, require_forward_acceptance

    record = dict(version=VERSION, sessions=60, net_return="0", drawdown="1", costs="0", evidence_sha256="b" * 64)

    def evidence(**changes):
        return Grant(**grant_values(forward={**record, **changes}))

    # A self-declared 60-session result cannot constitute forward evidence.
    accepted = spec(accept_forward=True, forward_hash=digest(forward_summary(evidence())))
    with pytest.raises(PolicyDenied, match="FORWARD_ACCEPTANCE_REQUIRED"):
        require_forward_acceptance(evidence(), accepted)
    for changed in [evidence(sessions=59), evidence(version="guidance-v1")]:
        fresh = spec(accept_forward=True, forward_hash=digest(forward_summary(changed)))
        with pytest.raises(PolicyDenied, match="FORWARD_ACCEPTANCE_REQUIRED"):
            require_forward_acceptance(changed, fresh)
    for grant in (
        Grant(**grant_values()),
        evidence(sessions=0),
        evidence(costs="1"),
        evidence(evidence_sha256="a" * 64),
    ):
        with pytest.raises(PolicyDenied, match="FORWARD_ACCEPTANCE_REQUIRED"):
            require_forward_acceptance(grant, accepted)
    with pytest.raises(PolicyDenied, match="FORWARD_ACCEPTANCE_REQUIRED"):
        require_forward_acceptance(evidence(), spec())


def test_daily_rollover_preserves_close_for_overnight_losses():
    from types import SimpleNamespace

    from src.execution.event_authority import mark_risk

    mandate = SimpleNamespace(risk={})
    limits = spec()
    mark_risk(mandate, limits, NOW, limits.capital, 0)
    with pytest.raises(PolicyDenied, match="MARKED_LOSS_LIMIT"):
        mark_risk(mandate, limits, NOW + timedelta(days=1), limits.capital - limits.daily_loss, 0)
    assert mandate.risk["opening"] == str(limits.capital)
    with pytest.raises(PolicyDenied, match="MARKED_LOSS_LIMIT"):
        mark_risk(mandate, limits, NOW + timedelta(days=1), limits.capital, 0)

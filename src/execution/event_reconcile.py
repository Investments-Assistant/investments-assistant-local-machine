"""Reconcile immutable IB IDs, executions and exact commissions before releasing reservations."""

from decimal import Decimal
from datetime import datetime

from src.execution.policy import PolicyDenied, digest, positive
from src.execution.broker_submission import _attempt_reference


def match_receipts(actual, intent, existing, open_orders, completed, executions, now):
    req = intent.request
    order = req["order"]
    reference = _attempt_reference(intent.attempt_id)
    permanent = intent.permanent_id
    ticket = None
    status = None
    missing_fee = False
    external = False
    fills = {fill["id"]: fill for fill in existing}
    families = {fill["family"]: fill["id"] for fill in existing}

    def bind(value):
        nonlocal permanent
        if not value or int(value) <= 0 or (permanent and str(value) != permanent):
            raise PolicyDenied("PERMANENT_ID_CONFLICT")
        permanent = str(value)

    for fill in executions:
        event = fill.execution
        key = (event.clientId, event.orderId)
        if event.orderRef != reference:
            if key == (req["client_id"], req["order_id"]) or str(event.permId) == permanent:
                raise PolicyDenied("ORDER_REFERENCE_CONFLICT")
            continue
        if (
            event.acctNumber != actual
            or key != (req["client_id"], req["order_id"])
            or fill.contract.conId != req["con_id"]
            or fill.contract.currency != "USD"
            or fill.contract.secType != "STK"
            or event.side != ("BOT" if order["side"] == "buy" else "SLD")
            or not event.execId
        ):
            raise PolicyDenied("EXECUTION_SCOPE_CONFLICT")
        bind(event.permId)
        commission = fill.commissionReport
        if commission.execId != event.execId or commission.currency != "USD":
            missing_fee = True
            continue
        quantity = positive(event.shares)
        price = positive(event.price)
        fee = Decimal(str(commission.commission))
        if not fee.is_finite() or fee < 0:
            raise PolicyDenied("INVALID_COMMISSION")
        execution_id = digest(event.execId)
        family = digest(event.execId.rsplit(".", 1)[0])
        item = dict(id=execution_id, family=family, quantity=str(quantity), price=str(price), fee=str(fee))
        if fills.get(execution_id, item) != item or families.get(family, execution_id) != execution_id:
            raise PolicyDenied("EXECUTION_REVISION_REVIEW")
        fills[execution_id] = item
        families[family] = execution_id
    for is_open, items in ((True, open_orders), (False, completed)):
        for trade in items:
            observed = trade.order
            if observed.orderRef != reference:
                external |= is_open
                continue
            if (
                trade.contract.conId != req["con_id"]
                or observed.account != actual
                or observed.action != order["side"].upper()
                or observed.orderType != "LMT"
                or positive(observed.lmtPrice) != Decimal(order["limit"])
                or positive(observed.totalQuantity) != Decimal(order["quantity"])
                or (is_open and (observed.clientId, observed.orderId) != (req["client_id"], req["order_id"]))
            ):
                raise PolicyDenied("ORDER_IDENTITY_CONFLICT")
            # TWS completed orders omit client and order IDs. They may close a
            # bound permanent ID but cannot establish it from editable text.
            if not is_open and not permanent:
                continue
            bind(observed.permId)
            if is_open:
                ticket = observed
            status = trade.orderStatus.status
    entries = list(fills.values())
    filled = sum(Decimal(entry["quantity"]) for entry in entries)
    quantity = Decimal(order["quantity"])
    fee = sum(Decimal(entry["fee"]) for entry in entries)
    breach = any(
        (
            Decimal(entry["price"]) > Decimal(order["limit"])
            if order["side"] == "buy"
            else Decimal(entry["price"]) < Decimal(order["limit"])
        )
        for entry in entries
    )
    reason = None
    if external or breach or fee > Decimal(order["fee"]) or filled > quantity:
        state, reason = "review", "UNEXPECTED_BROKER_ACTIVITY"
    elif missing_fee:
        state, reason = "uncertain", "AWAITING_COMMISSION"
    elif filled == quantity and not ticket:
        state = "filled"
    elif status in {"Cancelled", "ApiCancelled", "Inactive"} and not ticket:
        state = (
            "rejected"
            if status == "Inactive"
            else ("expired" if now >= datetime.fromisoformat(order["expires_at"]) else "cancelled")
        )
    elif ticket:
        state = "partial" if filled else "acknowledged"
    else:
        state, reason = "uncertain", "AWAITING_BROKER_EVIDENCE"
    return dict(status=state, reason=reason, fills=entries, permanent_id=permanent, reported=status), ticket

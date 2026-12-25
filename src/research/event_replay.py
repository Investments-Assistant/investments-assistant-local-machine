"""Chronological, single-instrument replay with no network, broker or live activation.

Factual receipt, model readiness and executable observations are separate records.
For equal timestamps we ingest revisions and quotes before assessing the signal.
No quote observed at or before a decision can fill that decision.
"""

from decimal import ROUND_UP, ROUND_DOWN, Decimal
from datetime import UTC, datetime, timedelta
from collections import Counter

from src.events.resolve import classify, identities
from src.execution.policy import PolicyDenied, digest, positive
from src.execution.numeric import execution_precision
from src.execution.event_strategy import (
    MAX_HOLD,
    MAX_MOVE_BPS,
    Limits,
    decide,
    price_order,
    quote_check,
    us_regular_session,
)


def timestamp(text):
    result = datetime.fromisoformat(text)
    if result.tzinfo is None:
        raise ValueError("Timezone-aware timestamps required")
    return result.astimezone(UTC)


def timeline(revisions, quotes):
    if len(revisions) + len(quotes) > 100000:
        raise ValueError("Replay input capacity exceeded")
    events = []
    seen = set()
    for item in revisions:
        received = timestamp(item["received_at"])
        key = item["revision_id"]
        if not key or key in seen:
            raise ValueError("Unique revision IDs required")
        seen.add(key)
        events.append((received, 0, item))
        ready = timestamp(item["ready_at"]) if item.get("ready_at") else received
        if ready < received:
            raise ValueError("Assessment predates receipt")
        events.append((ready, 2, item))
    for quote in quotes:
        received = timestamp(quote["received_at"])
        if timestamp(quote["observed_at"]) > received:
            raise ValueError("Quote predates observation")
        events.append((received, 1, quote))
    return sorted(events, key=lambda event: event[:2])


def possible_fill(order, quote, limits, now, slippage):
    """Marketable only at a subsequent two-sided observation, with worse-side tick rounding."""
    if timestamp(quote["observed_at"]) <= timestamp(order["decided_at"]) or timestamp(order["expires_at"]) <= now:
        return None
    bid, ask, fee = quote_check(limits, order["symbol"], quote, now)
    buy = order["side"] == "buy"
    quantity = Decimal(order["quantity"])
    capacity = positive(quote["ask_size" if buy else "bid_size"])
    if quantity > capacity or fee > Decimal(order["fee"]):
        return None
    base = ask if buy else bid
    price = (base * (1 + slippage if buy else 1 - slippage)).quantize(
        Decimal("0.01"), rounding=ROUND_UP if buy else ROUND_DOWN
    )
    if price <= 0 or (price > Decimal(order["limit"]) if buy else price < Decimal(order["limit"])):
        return None
    return dict(
        at=now.isoformat(),
        side=order["side"],
        quantity=quantity,
        price=price,
        fee=fee,
        slippage=abs(price - base) * quantity,
        spread=(ask - bid) * quantity / 2,
    )


@execution_precision
def replay_events(
    *,
    symbol: str,
    limits: Limits,
    revisions: list[dict],
    quotes: list[dict],
    model: str,
    strategy="news",
    slippage_bps=Decimal(0),
    shadow=False,
    carry=None,
):
    if strategy not in {"cash", "buy_and_hold", "price_only", "news"}:
        raise ValueError("Unknown comparison")
    if limits.environment != "simulator" or symbol not in limits.symbols or not model:
        raise ValueError("Frozen simulator universe and model required")
    if not Decimal(0) <= slippage_bps < 10000:
        raise ValueError("Invalid slippage")
    cash = peak = opening = limits.capital
    day = None
    drawdown = turnover = costs = shares = Decimal(0)
    halted = False
    last_quote = previous_mid = latest_key = bought_at = pending = None
    alerts, orders, fills, checks = [], [], [], []
    material, origins, eligible = set(), set(), {}
    day_counts = Counter()
    errors = Counter(false_alerts=0, missed_events=0, abstentions=0, unfilled=0)
    equity = cash
    if carry:
        # A forward session starts after every prior short-lived quote and order expired.
        cash, shares, peak, equity = (Decimal(carry[key]) for key in ("cash", "shares", "peak", "equity"))
        bought_at = timestamp(carry["bought_at"]) if carry["bought_at"] else None
        halted = carry["halted"]
    stream = None

    def request(now, buy, item=None, *, timed=False):
        nonlocal pending, stream
        revision = item["revision_id"] if item else None
        check = dict(at=now.isoformat(), revision=revision)
        checks.append(check)
        try:
            if pending or halted or now >= limits.expires_at or day_counts[now.date()] >= limits.max_orders_per_day:
                raise PolicyDenied("PENDING_HALTED_OR_LIMIT")
            if item and (not item.get("ready_at") or item.get("model") != model):
                raise PolicyDenied("MODEL_UNAVAILABLE")
            if item and revision != latest_key:
                raise PolicyDenied("SUPERSEDED_EVIDENCE")
            if not last_quote:
                raise PolicyDenied("MISSING_QUOTE")
            quote = last_quote
            if shadow and item:
                # Only a measured midpoint available before publication qualifies.
                prior = item.get("prior")
                if not prior:
                    raise PolicyDenied("MISSING_PRE_EVENT_REFERENCE")
                if (prior["feed"], prior["venue"]) != (quote["feed"], quote["venue"]):
                    raise PolicyDenied("INCOMPARABLE_REFERENCE")
                if timestamp(quote["observed_at"]) < timestamp(item["published_at"]):
                    raise PolicyDenied("NO_POST_EVENT_QUOTE")
                quote = dict(quote, reference=prior["mid"])
            reference = quote.get("reference")
            if reference:
                ask = positive(last_quote["ask"])
                check["move_pct"] = (ask / positive(reference) - 1) * 100
                check["above_price_limit"] = ask * 10000 > positive(reference) * (10000 + MAX_MOVE_BPS)
            sizing = dict(now=now, cash=cash, owned=shares, exposure=equity - cash)
            if item:
                signal = dict(
                    item,
                    symbol=symbol,
                    verified=eligible[revision]["verification"] == "confirmed",
                    outcome=item.get("outcome", "abstain"),
                )
                signal.pop("timer", None)
                order = decide(limits, signal, quote, **sizing)
            else:
                order = price_order(limits, symbol, last_quote, **sizing, buy=buy)
            pending = dict(order, decided_at=now.isoformat(), revision=revision, timed=timed, status="unfilled")
            stream = quote["feed"], quote["venue"]
            orders.append(pending)
            day_counts[now.date()] += 1
            check["result"] = order["side"]
        except PolicyDenied as exc:
            errors["abstentions"] += 1
            check["result"] = exc.code

    for now, kind, row in timeline(revisions, quotes):
        if pending and timestamp(pending["expires_at"]) <= now:
            pending = None
        if kind == 0:
            published = timestamp(row["published_at"]) if row.get("published_at") else None
            event = classify(
                row["headline"], issuer=row.get("issuer"), published=published, official=row.get("official") is True
            )
            if not event or event["symbol"] != symbol:
                errors["missed_events"] += int(row.get("expected_material") is True)
                continue
            group, origin, key = identities(event, dict(row, title=row["headline"]), now)
            if row.get("origin_id"):
                origin = digest(row["origin_id"])
            if (
                key in material
                or (group, origin, event["verification"]) in origins
                or ((group, origin, "confirmed") in origins and event["verification"] == "reported")
            ):
                continue
            material.add(key)
            origins.add((group, origin, event["verification"]))
            errors["false_alerts"] += int(row.get("expected_material") is False)
            latest_key = row["revision_id"]
            eligible[latest_key] = event
            alerts.append(
                dict(
                    revision=latest_key,
                    publication=row.get("published_at"),
                    source=row.get("source"),
                    origin_count=len({o for group_id, o, _ in origins if group_id == group}),
                    available_at=now.isoformat(),
                    origin=origin,
                    event=group,
                    verification=event["verification"],
                )
            )
            continue
        if kind == 2:
            if strategy == "news" and row["revision_id"] in eligible:
                request(now, None, row)
            continue
        if row["symbol"] != symbol:
            raise ValueError("Use one qualified instrument per path")
        try:
            if not us_regular_session(now) or not us_regular_session(timestamp(row["observed_at"])):
                raise PolicyDenied("MARKET_CLOSED")
            bid, ask, _ = quote_check(limits, symbol, row, now)
        except PolicyDenied:
            # A delayed, stale or halted update invalidates an earlier executable mark.
            last_quote = None
            if shadow:
                pending = None
            continue
        if last_quote and timestamp(last_quote["observed_at"]) > timestamp(row["observed_at"]):
            continue
        last_quote = row
        if shadow and pending and stream != (row["feed"], row["venue"]):
            pending = None
        delayed = (
            shadow
            and pending
            and timestamp(row["observed_at"]) < timestamp(pending["decided_at"]) + timedelta(seconds=1)
        )
        if pending and not delayed and (fill := possible_fill(pending, row, limits, now, slippage_bps / 10000)):
            signed = fill["quantity"] if fill["side"] == "buy" else -fill["quantity"]
            cash -= signed * fill["price"] + fill["fee"]
            shares += signed
            if cash < 0 or shares < 0:
                raise ValueError("Unfunded execution")
            if signed > 0:
                bought_at = now
            turnover += fill["quantity"] * fill["price"]
            costs += fill["fee"] + fill["spread"] + fill["slippage"]
            fills.append(fill)
            pending["status"] = "filled"
            pending = None
        if day != now.date():
            day = now.date()
            opening = equity if limits.version != "guidance-v1" else cash + shares * bid
        equity = cash + shares * bid
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
        halted |= opening - equity >= limits.daily_loss or peak - equity >= limits.drawdown
        mid = (bid + ask) / 2
        if not pending:
            if strategy == "news" and shares and now - bought_at >= MAX_HOLD:
                request(now, False, timed=True)
            elif strategy == "buy_and_hold" and not shares and not orders:
                request(now, True)
            elif (
                strategy == "price_only"
                and previous_mid is not None
                and ((mid > previous_mid and not shares) or (mid < previous_mid and shares))
            ):
                request(now, mid > previous_mid)
        previous_mid = mid
    errors["unfilled"] = sum(order["status"] == "unfilled" for order in orders)
    return dict(
        strategy=strategy,
        symbol=symbol,
        alerts=alerts,
        decisions=checks,
        orders=orders,
        fills=fills,
        metrics=dict(
            net_return_pct=round((equity / limits.capital - 1) * 100, 6),
            drawdown_pct=round(drawdown * 100, 6),
            turnover=round(turnover / limits.capital, 6),
            sample_size=len(fills),
            closed_trades=sum(fill["side"] == "sell" for fill in fills),
            costs=costs,
            sessions=len({timestamp(q["received_at"]).date() for q in quotes}),
            **errors,
        ),
        model=model,
        version=limits.version,
        input_sha256=digest([revisions, quotes]),
        carry=dict(
            cash=str(cash),
            shares=str(shares),
            peak=str(peak),
            equity=str(equity),
            halted=halted,
            bought_at=bought_at.isoformat() if bought_at else None,
        ),
        verdict="INSUFFICIENT EVIDENCE",
    )

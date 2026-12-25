"""Bounded hypothetical comparison. Neither persisted orders nor execution dependencies."""

from bisect import bisect_left
from decimal import Decimal
from datetime import timedelta
from collections import Counter

from src.execution.policy import PolicyDenied, digest, positive
from src.execution.numeric import execution_precision
from src.research.event_replay import timestamp, replay_events
from src.execution.event_strategy import VERSION, Limits, direction, quote_check, us_regular_session

BRANCHES = ("cash", "buy_and_hold", "rules", "local")
ASSUMPTIONS = dict(
    spread="observed bid/ask",
    fee_usd="0",
    slippage_bps="1",
    minimum_delay_seconds=1,
    fill="Later same-feed full-size observation within limit and expiry. USD shares, no FX.",
    reference="Last permitted same-venue midpoint before publication, at most 15 minutes old.",
)


def practice_limits(symbol, until):
    return Limits(
        environment="simulator",
        approved=True,
        symbols=[symbol],
        expires_at=until,
        capital="1000",
        max_position="500",
        max_order="250",
        daily_loss="100",
        drawdown="150",
    )


def _normalize(raw, spec, symbol, received, failures):
    """Unknown sizes or halt state must also invalidate any previous mark."""
    row = dict(raw)
    if row.get("halted") is None:
        failures["UNKNOWN_HALT"] += 1
    try:
        multiplier = 1
        if row.get("size_unit") == "round_lots":
            multiplier = row.get("shares_per_lot")
        elif row.get("size_unit") != "shares":
            raise ValueError
        if type(multiplier) is not int or not 1 <= multiplier <= 10000:
            raise ValueError
        for key in ("bid_size", "ask_size"):
            size = positive(row.get(key)) * multiplier
            if size != int(size):
                raise ValueError
            row[key] = int(size)
    except (ValueError, PolicyDenied):
        failures["UNKNOWN_LIQUIDITY"] += 1
        row["halted"] = None
    row.update(fee=ASSUMPTIONS["fee_usd"], reference=None)
    try:
        observed = timestamp(row["observed_at"])
        if not us_regular_session(received) or not us_regular_session(observed):
            raise PolicyDenied("MARKET_CLOSED")
        bid, ask, _ = quote_check(spec, symbol, row, received)
        row["reference"] = str((bid + ask) / 2)
    except PolicyDenied as exc:
        failures[exc.code] += 1
        row["halted"] = None
    return row


@execution_precision
def compare(*, symbol, limits, revisions, quotes, model, carry=None):
    if limits.environment != "simulator" or limits.version != VERSION or not model:
        raise ValueError("Current research profile required")
    if len(revisions) > 500 or len(quotes) > 5000:
        raise ValueError("Shadow input capacity exceeded")
    failures = Counter()
    observations, clocks, sessions = [], [], set()
    newest = {}
    for raw in sorted(quotes, key=lambda row: timestamp(row["received_at"])):
        received = timestamp(raw["received_at"])
        row = _normalize(raw, limits, symbol, received, failures)
        if row["reference"]:
            stream = row["feed"], row["venue"]
            observed = timestamp(row["observed_at"])
            if stream in newest and observed <= newest[stream]:
                failures["DUPLICATE_OR_OLDER_QUOTE"] += 1
                row.update(reference=None, halted=None)
            else:
                newest[stream] = observed
                sessions.add(received.date())
        observations.append(row)
        clocks.append(received)

    local, rules = [], []
    for item in revisions:
        received = timestamp(item["received_at"])
        published = timestamp(item["published_at"]) if item.get("published_at") else None
        index = bisect_left(clocks, published) - 1 if published and published <= received else -1
        prior = None
        if index >= 0 and published - timestamp(observations[index]["observed_at"]) <= timedelta(minutes=15):
            base = observations[index]
            if base["reference"]:
                prior = dict(feed=base["feed"], venue=base["venue"], mid=base["reference"])
        if prior is None:
            failures["MISSING_PRE_EVENT_REFERENCE"] += 1
        if item.get("failure") in {"MODEL_TIMEOUT", "MODEL_UNAVAILABLE_OR_INVALID", "QUEUE_DEADLINE_OR_CLOCK"}:
            failures[item["failure"]] += 1
        elif not item.get("ready_at") or item.get("model") != model:
            failures["MODEL_UNAVAILABLE"] += 1
        local.append(dict(item, prior=prior))
        # Rules need no model. They may decide as soon as the report arrives.
        rules.append(
            dict(
                item,
                prior=prior,
                model=model,
                ready_at=item["received_at"],
                outcome=direction(item["headline"], version=limits.version, as_of=received) or "abstain",
            )
        )

    results, close = {}, {}
    for branch in BRANCHES:
        path = replay_events(
            symbol=symbol,
            limits=limits,
            model=model,
            quotes=observations,
            strategy=branch if branch in ("cash", "buy_and_hold") else "news",
            revisions=rules if branch == "rules" else local,
            slippage_bps=Decimal(ASSUMPTIONS["slippage_bps"]),
            shadow=True,
            carry=carry[branch] if carry else None,
        )
        stats = path["metrics"]
        close[branch] = path["carry"]
        results[branch] = dict(
            net_return=str(stats["net_return_pct"]),
            drawdown=str(stats["drawdown_pct"]),
            costs=str(stats["costs"]),
            fills=stats["sample_size"],
            closed_trades=stats["closed_trades"],
            abstentions=stats["abstentions"],
            unfilled=stats["unfilled"],
            eligible=sum(bool(order["revision"]) for order in path["orders"]),
        )
    return dict(
        hypothetical=True,
        symbol=symbol,
        sessions=len(sessions),
        observations=len(quotes),
        usable=sum(bool(row["reference"]) for row in observations),
        events=len(revisions),
        failures=dict(failures),
        results=results,
        assumptions=ASSUMPTIONS,
        carry=close,
        input_sha256=digest([quotes, revisions]),
    )


async def owner_inputs(session, owner, symbol, start, end, *, public_only=False):
    """Use recorded availability and model readiness. Do not fetch, infer or reassess here."""
    from sqlalchemy import select

    from src.db.models import NewsArticle, NewsRevision
    from src.events.models import Finding, EventWork
    from src.news.visibility import visible_to
    from src.news.source_models import MarketQuote

    quote_history = (
        select(MarketQuote.observation)
        .where(
            MarketQuote.user_id == owner,
            MarketQuote.symbol == symbol,
            MarketQuote.received_at >= start,
            MarketQuote.received_at < end,
        )
        .order_by(MarketQuote.received_at, MarketQuote.id)
        .limit(5001)
    )
    statement = (
        select(
            EventWork,
            NewsRevision.evidence["title"].as_string(),
            NewsRevision.evidence["published_at"].as_string(),
            NewsRevision.evidence["provenance"]["source_policy"]["sha256"].as_string(),
            NewsRevision.evidence["provenance"]["source_policy"]["identity"].as_string(),
            Finding.ready_at,
            Finding.assessment["outcome"].as_string(),
            Finding.assessment["reason"].as_string(),
        )
        .join(NewsRevision, NewsRevision.id == EventWork.revision_id)
        .join(NewsArticle, NewsArticle.id == EventWork.article_id)
        .join(Finding, Finding.revision_id == EventWork.revision_id)
        .where(
            Finding.user_id == owner,
            Finding.symbol == symbol,
            Finding.received_at == EventWork.received_at,
            NewsRevision.available_at == EventWork.received_at,
            NewsRevision.article_id == NewsArticle.id,
            NewsArticle.user_id.is_not_distinct_from(EventWork.owner),
            EventWork.received_at >= start,
            EventWork.received_at < end,
            visible_to(None if public_only else owner),
        )
        .order_by(EventWork.received_at, EventWork.revision_id)
        .limit(501)
    )
    if public_only:
        statement = statement.where(EventWork.manual.is_(False))
        quote_history = quote_history.where(MarketQuote.observation["manual"].as_boolean().is_(False))
    quotes = list(await session.scalars(quote_history))
    revisions = []
    for work, headline, published, policy, identity, ready, outcome, reason in await session.execute(statement):
        if not headline:
            continue
        revisions.append(
            dict(
                revision_id=work.revision_id,
                issuer=work.issuer,
                headline=headline,
                published_at=published,
                official=work.official,
                manual=work.manual,
                policy=digest([identity, policy]),
                received_at=work.received_at.isoformat(),
                ready_at=ready.isoformat() if ready and ready < end else None,
                outcome=outcome or "abstain",
                failure=reason,
                model="recorded-assessment",
            )
        )
    return dict(symbol=symbol, quotes=quotes, revisions=revisions, model="recorded-assessment")

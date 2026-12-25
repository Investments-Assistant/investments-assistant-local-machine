"""Use only owner-visible, time-bounded revisions. Never ask the model to calculate a figure."""

import re
from decimal import Decimal
from datetime import datetime, timedelta

from sqlalchemy import select

from src.db.models import NewsArticle, NewsRevision
from src.events.models import Finding, EventWork
from src.news.retention import policy_eligible
from src.news.source_models import MarketQuote
from src.execution.event_strategy import direction
from src.agent.clients.news_analysis import instruction_quote

# Accept a single explicitly labelled point forecast. No conversion, inferred year or ranges.
FORECAST = re.compile(
    r"\b(?P<period>(?:FY|Q[1-4])\s*20[0-9]{2})\s+"
    r"(?P<metric>revenue|operating income|net income)\s+guidance\s+(?:of|to|at)\s+"
    r"(?P<currency>USD|EUR|GBP|JPY)\s+(?P<value>[0-9]{1,12}(?:\.[0-9]{1,6})?)\s+"
    r"(?P<unit>million|billion|thousand)\.?\s*$",
    re.I,
)


def forecast(title):
    match = FORECAST.search(title)
    if not match or re.search(r"\d|%|\b(?:range|between|from|approximately|about)\b", title[: match.start()], re.I):
        return None
    fields = match.groupdict()
    fields["period"] = re.sub(r"\s+", "", fields["period"].upper())
    fields["metric"] = fields["metric"].lower()
    fields["unit"] = fields["unit"].lower()
    fields["currency"] = fields["currency"].upper()
    return fields


def comparison(current, previous, current_id, previous_id):
    if not current or not previous:
        return None
    dimensions = {k: v for k, v in current.items() if k != "value"}
    if any(previous[key] != value for key, value in dimensions.items()):
        return None
    return dict(
        **dimensions,
        previous=previous["value"],
        current=current["value"],
        delta=str(Decimal(current["value"]) - Decimal(previous["value"])),
        previous_id=previous_id,
        current_id=current_id,
    )


def _periods(title):
    matches = re.findall(r"\b(Q[1-4]|FY)(?:[\s'’-]*(?:20)?(\d{2}))?\b", title, re.I)
    return {(label.upper(), year) for label, year in matches}


async def related(session, work, finding, evidence, now):
    """Keep up to one earlier comparison, contrary update and distinct report."""
    if finding.kind == "macro":
        return [], None
    query = (
        select(Finding, NewsRevision.evidence, EventWork.origin)
        .join(NewsRevision, NewsRevision.id == Finding.revision_id)
        .join(NewsArticle, NewsRevision.article_id == NewsArticle.id)
        .join(EventWork, EventWork.revision_id == NewsRevision.id)
        .where(
            Finding.user_id == finding.user_id,
            Finding.symbol == finding.symbol,
            Finding.kind == finding.kind,
            Finding.revision_id != finding.revision_id,
            Finding.received_at <= now,
            EventWork.owner.is_not_distinct_from(work.owner),
            NewsArticle.user_id.is_not_distinct_from(work.owner),
            EventWork.manual == work.manual,
            policy_eligible(),
        )
        .order_by(
            (Finding.event_id == finding.event_id).desc(),
            Finding.verification.in_(("correction", "denied")).desc(),
            Finding.received_at.desc(),
            Finding.id,
        )
        .limit(32)
    )
    primary = evidence["title"]
    signal = direction(primary, as_of=now)
    periods = _periods(primary)
    current = forecast(primary)
    change = None
    reports = {}
    seen = {work.origin}
    for other, item, origin in await session.execute(query):
        title = item["title"]
        if origin in seen or instruction_quote(title):
            continue
        # Publication dates can differ across updates to one explicit forecast.
        # Keep distinct alert IDs, but compare matching periods before acting.
        different_period = periods != _periods(title)
        same_event = other.event_id == finding.event_id or (bool(periods) and not different_period)
        contrary = other.verification in ("denied", "correction")
        alternative = direction(title, as_of=now)
        if same_event and (contrary or (not different_period and signal and alternative and signal != alternative)):
            relation = "contrary"
        elif (
            current
            and not change
            and finding.verification == other.verification == "confirmed"
            and other.received_at < finding.received_at
            and item.get("published_at")
            and evidence.get("published_at")
            and datetime.fromisoformat(item["published_at"]) < datetime.fromisoformat(evidence["published_at"])
            and (change := comparison(current, forecast(title), finding.revision_id, other.revision_id))
        ):
            relation = "prior"
        elif (
            same_event
            and not different_period
            and item["source"] != evidence["source"]
            and other.verification in ("reported", "confirmed")
            and (signal == alternative if signal else finding.kind != "earnings")
        ):
            relation = "related"
        else:
            continue
        seen.add(origin)
        reports.setdefault(relation, dict(id=other.revision_id, title=title[:180], relation=relation))
    return list(reports.values()), change


async def annotate(session, user_id, rows):
    """Resolve references at read time so supporting text expires with its own source."""
    references = {ref["id"] for row in rows for ref in (row["assessment"] or {}).get("sources", [])}
    if not references:
        return rows
    query = (
        select(Finding.revision_id, NewsRevision.evidence)
        .join(NewsRevision, NewsRevision.id == Finding.revision_id)
        .join(NewsArticle, NewsArticle.id == NewsRevision.article_id)
        .where(Finding.user_id == user_id, Finding.revision_id.in_(references), policy_eligible())
    )
    records = dict((await session.execute(query)).all())
    for row in rows:
        result = row["assessment"]
        if not result or "sources" not in result:
            continue
        sources = [
            ref | dict(title=item["title"][:500], source=item["source"], published_at=item.get("published_at"))
            for ref in result["sources"]
            if (item := records.get(ref["id"]))
        ]
        change = result.get("comparison")
        if change and change["previous_id"] not in records:
            change = None
        row["assessment"] = result | dict(sources=sources, comparison=change)
    return rows


async def price_context(session, user_id, quote, published_at):
    """A measured pre-event price must have been observed and received before publication."""
    if not quote or not published_at:
        return quote
    event_time = datetime.fromisoformat(published_at)
    if datetime.fromisoformat(quote["observed_at"]) < event_time:
        return quote
    prior = await session.scalar(
        select(MarketQuote.observation)
        .where(
            MarketQuote.user_id == user_id,
            MarketQuote.symbol == quote["symbol"],
            MarketQuote.received_at < event_time,
            MarketQuote.received_at >= event_time - timedelta(minutes=15),
            *(MarketQuote.observation[k].as_string() == quote[k] for k in ("feed", "venue", "currency")),
            MarketQuote.observation["manual"].as_boolean() == quote["manual"],
        )
        .order_by(MarketQuote.received_at.desc(), MarketQuote.id.desc())
        .limit(1)
    )
    if (
        not prior
        or prior.get("delay_seconds")
        or datetime.fromisoformat(prior["observed_at"]) < event_time - timedelta(minutes=15)
    ):
        return quote
    midpoint = (Decimal(prior["ask"]) + Decimal(prior["bid"])) / 2
    return quote | dict(reference=str(midpoint), reference_basis="pre_event", reference_at=prior["observed_at"])

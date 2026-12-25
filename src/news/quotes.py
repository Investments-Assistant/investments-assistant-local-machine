"""Owner-scoped quote evidence. Manual and IEX observations cannot qualify an IBKR route."""

import re
from typing import Literal, Annotated
from decimal import Decimal
from datetime import UTC, timedelta

import httpx
from pydantic import Field, BaseModel, ConfigDict, StrictBool, AwareDatetime
from sqlalchemy import func, delete, select

from src import config
from src.news.http import PublicFetchError, retry_delay
from src.execution.policy import PolicyDenied
from src.security.sessions import assert_active
from src.news.source_models import MarketQuote

SYMBOL = r"^[A-Z][A-Z0-9.]{0,9}$"
Price = Annotated[Decimal, Field(gt=0, decimal_places=8, max_digits=18, allow_inf_nan=False)]


class QuoteImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(pattern=SYMBOL)
    bid: Price
    ask: Price
    bid_size: int = Field(strict=True, gt=0, le=1_000_000_000)
    ask_size: int = Field(strict=True, gt=0, le=1_000_000_000)
    venue: str = Field(default="SIM", pattern=r"^[A-Za-z0-9._ -]{1,32}$")
    feed: str = Field(default="manual", pattern=r"^[A-Za-z0-9._ -]{1,32}$")
    currency: str = Field(default="USD", pattern=r"^[A-Z]{3}$")
    session: Literal["regular", "pre", "post", "overnight", "closed", "unknown"] = "regular"
    observed_at: AwareDatetime | None = None
    delay_seconds: int = Field(default=0, ge=0, le=604800, strict=True)
    reference: Price | None = None
    halted: StrictBool = False
    fee: Decimal | None = Field(default=Decimal(0), ge=0, max_digits=18, decimal_places=8, allow_inf_nan=False)


async def _store(session, user_id, value, *, manual, received):
    await assert_active(session, user_id)
    observed = value.observed_at or received
    if observed > received or value.bid > value.ask:
        raise ValueError("Invalid quote time or inverted spread")
    quote = value.model_dump(mode="json") | {
        "observed_at": observed.astimezone(UTC).isoformat(),
        "received_at": received.isoformat(),
        "manual": manual,
        "entitled": not manual,
        "size_unit": "shares" if manual else "round_lots",
    }
    if not manual:
        # A latest IEX quote has no halt flag, guaranteed broker fee or all-market liquidity.
        quote.update(halted=None, fee=None, reference=None)
    session.add(MarketQuote(user_id=user_id, symbol=value.symbol, received_at=received, observation=quote))
    await session.flush()
    return quote


async def import_quote(session, user_id: str, data: dict):
    """Server stamps receipt time. No client can grant API entitlement or backdate receipt."""
    parsed = QuoteImport.model_validate(data)
    if parsed.reference is None:
        raise ValueError("Include the pre-event reference price")
    received = await session.scalar(select(func.clock_timestamp()))
    return await _store(session, user_id, parsed, manual=True, received=received)


async def latest_quote(session, user_id: str, symbol: str):
    """Return stale observations too. Execution validates both clocks independently."""
    return await session.scalar(
        select(MarketQuote.observation)
        .where(MarketQuote.user_id == user_id, MarketQuote.symbol == symbol)
        .order_by(MarketQuote.received_at.desc(), MarketQuote.id.desc())
        .limit(1)
    )


QUOTE_BATCH = 2000
EXPIRY_INTERVAL = 300


def expired_quotes():
    return (
        select(MarketQuote.id)
        .where(MarketQuote.received_at < func.now() - timedelta(days=30))
        .order_by(MarketQuote.received_at, MarketQuote.id)
    )


async def prune_quotes(session):
    # Take only expired observations. The committed account journal is independent.
    batch = expired_quotes().limit(QUOTE_BATCH).with_for_update(skip_locked=True)
    result = await session.execute(delete(MarketQuote).where(MarketQuote.id.in_(batch)))
    return result.rowcount


def iex_scope(owner):
    cfg = config.settings
    if cfg.offline:
        raise PolicyDenied("OFFLINE")
    if not owner or cfg.iex_owner_user_id != owner or cfg.iex_zero_cost_entitled is not True:
        raise PolicyDenied("IEX_FREE_ENTITLEMENT_REQUIRED")
    if not cfg.alpaca_api_key or not cfg.alpaca_secret_key:
        raise PolicyDenied("IEX_CREDENTIALS_REQUIRED")
    symbols = sorted(set(cfg.iex_symbols))
    if not 1 <= len(symbols) <= 20 or not all(re.fullmatch(SYMBOL, symbol) for symbol in symbols):
        raise PolicyDenied("IEX_SYMBOLS_REQUIRED")
    return symbols


def _market_session(timestamp):
    import pandas as pd
    import exchange_calendars as calendars

    traded = pd.Timestamp(timestamp).floor("min")
    return "regular" if calendars.get_calendar("XNYS").is_open_on_minute(traded) else "closed"


def parse_iex(payload, symbols):
    if not isinstance(payload, dict) or set(payload.get("quotes") or {}) != set(symbols):
        raise PublicFetchError("IEX_INCOMPLETE")
    rows = []
    for symbol in symbols:
        item = payload["quotes"][symbol]
        if item.get("bx") != "V" or item.get("ax") != "V":
            raise PublicFetchError("IEX_VENUE_UNVERIFIED")
        value = QuoteImport(
            symbol=symbol,
            venue="IEX",
            feed="Alpaca IEX",
            bid=item["bp"],
            ask=item["ap"],
            bid_size=item["bs"],
            ask_size=item["as"],
            observed_at=item["t"],
            fee=None,
        )
        if value.observed_at is None or value.bid > value.ask:
            raise PublicFetchError("IEX_INVALID_QUOTE")
        value.session = _market_session(value.observed_at)
        rows.append(value)
    return rows


async def fetch_iex(owner):
    """One explicit Basic feed request. Never select SIP or follow redirects with keys."""
    from src.news.traffic import household

    symbols = iex_scope(owner)
    headers = {
        "APCA-API-KEY-ID": config.settings.alpaca_api_key,
        "APCA-API-SECRET-KEY": config.settings.alpaca_secret_key,
        "Accept-Encoding": "identity",
    }
    with household.pull("iex", 65537) as transfer:
        async with (
            httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client,
            client.stream(
                "GET",
                "https://data.alpaca.markets/v2/stocks/quotes/latest",
                params={"symbols": ",".join(symbols), "feed": "iex"},
                headers=headers,
            ) as response,
        ):
            if response.status_code != 200:
                raise PublicFetchError(
                    f"IEX_HTTP_{response.status_code}", retry_after=retry_delay(response.headers.get("retry-after"))
                )
            if response.headers.get("content-encoding", "identity") != "identity":
                raise PublicFetchError("IEX_ENCODING_UNSUPPORTED")
            body = bytearray()
            async for part in response.aiter_bytes():
                transfer.received += len(part)
                body.extend(part)
                if len(body) > 65536:
                    raise PublicFetchError("IEX_RESPONSE_TOO_LARGE")
    import json

    from src.news.sources import source_work

    payload = json.loads(body, parse_float=Decimal)
    return await source_work.arun(parse_iex, payload, symbols, timeout=5)

"""Versioned guidance rules shared by chronological replay and every route."""

import re
from typing import Literal, Annotated
from decimal import Decimal
from datetime import UTC, datetime, timedelta

from pydantic import Field, BaseModel, ConfigDict, StrictBool, AwareDatetime, model_validator

from src.execution.policy import PolicyDenied, positive
from src.execution.numeric import execution_precision

VERSION = "guidance-v2"
MAX_MOVE_BPS = 200
MAX_HOLD = timedelta(days=5)
MAX_RECEIPT_AGE = timedelta(seconds=120)
MAX_NEWS_AGE = timedelta(minutes=15)
Money = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=4, allow_inf_nan=False)]
Fee = Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=4, allow_inf_nan=False)]
Symbol = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9.]{0,9}$")]


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal["guidance-v1", "guidance-v2"] = VERSION
    environment: Literal["simulator", "paper", "live"]
    account_id: str | None = Field(default=None, min_length=1, max_length=36)
    symbols: list[Symbol] = Field(min_length=1, max_length=20)
    capital: Money
    max_position: Money
    max_order: Money
    daily_loss: Money
    drawdown: Money
    max_orders_per_day: int = Field(default=4, ge=1, le=50, strict=True)
    quote_age_seconds: int = Field(default=30, ge=1, le=60, strict=True)
    max_spread_bps: int = Field(default=50, ge=0, le=100, strict=True)
    fee_ceiling: Fee = Decimal(0)
    currency: Literal["USD"] = "USD"
    session: Literal["regular"] = "regular"
    expires_at: AwareDatetime = Field(default_factory=lambda: datetime.now(UTC) + timedelta(days=7))
    approved: StrictBool
    accept_forward: StrictBool = False
    forward_hash: str | None = None

    @model_validator(mode="after")
    def consistent(self):
        if not self.approved or len(set(self.symbols)) != len(self.symbols):
            raise ValueError("Approve one explicit universe")
        if not self.max_order <= self.max_position <= self.capital:
            raise ValueError("Require order <= position <= capital")
        if (self.environment == "simulator") != (self.account_id is None):
            raise ValueError("Select exactly one broker account for an external mandate")
        if self.environment == "live" and not (self.accept_forward and self.forward_hash):
            raise ValueError("Review and accept this version's forward results first")
        return self


def us_regular_session(now):
    import pandas as pd
    import exchange_calendars as calendars

    return calendars.get_calendar("XNYS").is_open_on_minute(pd.Timestamp(now).floor("min"))


def mixed_or_outdated(text: str, as_of: datetime | None = None) -> bool:
    """Do not reduce contradictory forecasts or historical guidance to a single direction."""
    if re.search(
        r"\b(but|however|despite|while|mixed|offset|previously|last year|prior year|earlier|historical|"
        r"conditional|subject to|unless|assuming|contingent|provided that|pending|depends? on|"
        r"if|may|could|might|would|"
        r"denie[sd]|not|no longer|rumou?r\w*|reportedly|alleg\w*|considers?|plans?|expects?|should)\b|\?",
        text,
        re.I,
    ):
        return True
    up = re.search(r"\b(rais\w*|lift\w*|increas\w*|upgrad\w*|higher|boost\w*)\b", text, re.I)
    down = re.search(
        r"\b(cuts?|cutting|lower\w*|reduc\w*|downgrad\w*|withdraw\w*|withdrew|decreas\w*|"
        r"slash\w*|trim\w*|scrap\w*|suspend\w*|weaken\w*)\b",
        text,
        re.I,
    )
    if up and down:
        return True
    if as_of is None:
        return False
    years = re.findall(r"\b(?:(?:fy|q[1-4])[\s'’-]*)?(20\d{2})\b", text, re.I)
    short_years = re.findall(r"\b(?:fy|q[1-4])[\s'’-]*(\d{2})\b", text, re.I)
    return any(int(year) < as_of.year for year in years) or any(2000 + int(y) < as_of.year for y in short_years)


def direction(headline: str, *, version=VERSION, as_of: datetime | None = None) -> str:
    """Only direct issuer guidance changes qualify. Reject mixed and conditional language."""
    if version != "guidance-v1" and (version != VERSION or mixed_or_outdated(headline, as_of)):
        return ""
    if re.search(
        r"\b(if|may|might|could|would|not|never|rumou?r|denies|reportedly|expects|plans|should|fake)\b|\?",
        headline,
        re.I,
    ):
        return ""
    actions = re.findall(
        r"\b(raises?|raised|cuts?|lowers?|lowered|withdraws?|withdrew)\s+"
        r"(?:(?:its|annual|revenue|full.year|earnings|FY\d{2,4}|Q[1-4])\s+){0,3}guidance\b",
        headline,
        re.I,
    )
    if len(actions) != 1:
        return ""
    return "candidate buy" if actions[0].lower().startswith("rai") else "candidate exit"


def check_news(evidence: dict, now: datetime, external: bool, *, version=VERSION):
    if evidence.get("timer"):
        if evidence.get("outcome") != "candidate exit":
            raise PolicyDenied("TIME_EXIT_ONLY")
        return
    if not evidence.get("revision_id") or evidence.get("verified") is not True or evidence.get("official") is not True:
        raise PolicyDenied("VERIFIED_ISSUER_REQUIRED")
    if external and evidence.get("manual") is not False:
        raise PolicyDenied("SIMULATOR_EVIDENCE_ONLY")
    if evidence.get("outcome") not in {"candidate buy", "candidate exit"} or (
        evidence["outcome"]
        != (
            direction(evidence["headline"], version=version, as_of=now)
            if "headline" in evidence
            else evidence.get("direction")
        )
    ):
        raise PolicyDenied("NO_QUALIFYING_GUIDANCE")
    published, received = (datetime.fromisoformat(evidence[key]) for key in ("published_at", "received_at"))
    if not published <= received <= now or now - received > MAX_RECEIPT_AGE or now - published > MAX_NEWS_AGE:
        raise PolicyDenied("NEWS_EXPIRED")


@execution_precision
def quote_check(spec: Limits, symbol: str, quote: dict | None, now: datetime):
    if not quote or quote.get("symbol") != symbol or quote.get("currency") != spec.currency:
        raise PolicyDenied("NO_MATCHING_QUOTE_OR_FX")
    if not quote.get("venue") or not quote.get("feed") or quote.get("session") != spec.session:
        raise PolicyDenied("SESSION_OR_VENUE")
    if quote.get("delay_seconds") != 0 or quote.get("halted") is not False:
        raise PolicyDenied("DELAYED_OR_HALTED")
    if spec.environment != "simulator" and (
        quote.get("entitled") is not True
        or quote.get("manual") is not False
        or quote["venue"] != "SMART"
        or quote["feed"] != "IBKR"
    ):
        raise PolicyDenied("EXECUTABLE_ENTITLEMENT_REQUIRED")
    observed, received = (datetime.fromisoformat(quote[key]) for key in ("observed_at", "received_at"))
    if not observed <= received <= now or now - observed > timedelta(seconds=spec.quote_age_seconds):
        raise PolicyDenied("STALE_QUOTE")
    bid, ask = positive(quote["bid"]), positive(quote["ask"])
    if bid > ask or (ask - bid) * 20000 > spec.max_spread_bps * (ask + bid):
        raise PolicyDenied("SPREAD_LIMIT")
    fee = quote.get("fee")
    if fee is None or not Decimal(0) <= Decimal(str(fee)) <= spec.fee_ceiling:
        raise PolicyDenied("UNKNOWN_OR_EXCESS_COST")
    return bid, ask, Decimal(str(fee))


@execution_precision
def decide(
    spec: Limits,
    evidence: dict,
    quote: dict | None,
    *,
    now: datetime,
    cash: Decimal,
    owned: Decimal,
    exposure: Decimal,
    lot=Decimal(1),
    tick=Decimal("0.01"),
) -> dict:
    """One position per issuer, whole lots, USD cash only. No implicit FX borrowing."""
    symbol = evidence["symbol"]
    if symbol not in spec.symbols:
        raise PolicyDenied("NOT_ALLOWLISTED")
    if now >= spec.expires_at:
        raise PolicyDenied("MANDATE_EXPIRED")
    check_news(evidence, now, spec.environment != "simulator", version=spec.version)
    return price_order(
        spec,
        symbol,
        quote,
        now=now,
        cash=cash,
        owned=owned,
        exposure=exposure,
        lot=lot,
        tick=tick,
        buy=evidence["outcome"] == "candidate buy",
    )


@execution_precision
def price_order(spec, symbol, quote, *, now, cash, owned, exposure, buy, lot=Decimal(1), tick=Decimal("0.01")):
    """Common limits and sizing, including for the replay's no-news controls."""
    bid, ask, fee = quote_check(spec, symbol, quote, now)
    lot, tick = positive(lot), positive(tick)
    limit = ask if buy else bid
    if limit % tick or lot != lot.to_integral_value():
        raise PolicyDenied("TICK_MISMATCH")
    if buy:
        if owned:
            raise PolicyDenied("ALREADY_LONG")
        reference = positive(quote.get("reference"))
        if ask * 10000 > reference * (10000 + MAX_MOVE_BPS):
            raise PolicyDenied("MOVE_ALREADY_OBSERVED")
    elif owned <= 0:
        raise PolicyDenied("NO_ALLOCATED_SHARES")
    if fee > cash:
        raise PolicyDenied("INSUFFICIENT_SETTLED_CASH")
    budget = min(spec.max_order, spec.max_position, spec.capital - exposure, cash) if buy else spec.max_order
    liquidity = positive(quote["ask_size" if buy else "bid_size"])
    quantity = min((budget - fee) // limit, liquidity)
    if not buy:
        quantity = min(quantity, owned)
    quantity = quantity // lot * lot
    if quantity <= 0:
        raise PolicyDenied("NO_HEADROOM")
    return dict(
        symbol=symbol,
        side="buy" if buy else "sell",
        quantity=str(quantity),
        limit=str(limit),
        fee=str(fee),
        reserved_cash=str(quantity * limit + fee if buy else fee),
        reserved_shares=str(0 if buy else quantity),
        expires_at=min(
            spec.expires_at, datetime.fromisoformat(quote["observed_at"]) + timedelta(seconds=spec.quote_age_seconds)
        ).isoformat(),
    )

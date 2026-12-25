"""Conservative issuer and event attribution for short, noisy headlines."""

import re
from typing import Annotated
from pathlib import Path
from datetime import date
from dataclasses import dataclass

from pydantic import Field, BaseModel, ConfigDict, TypeAdapter

from src.config import settings
from src.execution.policy import digest
from src.agent.clients.news_analysis import instruction_quote


@dataclass(frozen=True)
class Instrument:
    symbol: str
    issuer: str
    aliases: tuple[str, ...]
    exchange: str = "NASDAQ"
    currency: str = "USD"


# SEC CIKs identify issuers. Trading still requires a separately qualified contract.
DEFAULTS = {
    "0001045810": Instrument("NVDA", "NVIDIA Corporation", ("NVIDIA",)),
    "0000789019": Instrument("MSFT", "Microsoft Corporation", ("Microsoft",)),
    "0000320193": Instrument("AAPL", "Apple Inc", ("Apple Computer",)),
    "0000002488": Instrument("AMD", "Advanced Micro Devices", ()),
    "0001652044": Instrument("GOOGL", "Alphabet Inc", ("Google LLC",)),
    "0001018724": Instrument("AMZN", "Amazon.com Inc", ("Amazon.com",)),
    "0001326801": Instrument("META", "Meta Platforms", ("Facebook Inc",)),
    "0000050863": Instrument("INTC", "Intel Corporation", ("Intel",)),
}
HISTORICAL_ROLES = (
    ("Jensen Huang", "0001045810", date(2020, 1, 1), date(2025, 12, 31)),
    ("Satya Nadella", "0000789019", date(2020, 1, 1), date(2025, 12, 31)),
)

Label = Annotated[str, Field(min_length=2, max_length=100, pattern=r"^[^\x00-\x1f]+$")]


class Role(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: Label
    start: date
    end: date


class RegistryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    cik: str = Field(pattern=r"^\d{10}$")
    symbol: str = Field(pattern=r"^[A-Z][A-Z0-9.]{0,9}$")
    issuer: Label
    aliases: list[Label] = Field(default_factory=list, max_length=20)
    exchange: str = Field(pattern=r"^[A-Z][A-Z0-9.]{1,15}$")
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    roles: list[Role] = Field(default_factory=list, max_length=30)


def load_registry(path):
    """Local overrides are reviewed at startup. Existing issuer IDs must remain stable."""
    registry = DEFAULTS.copy()
    roles = list(HISTORICAL_ROLES)
    if not isinstance(path, (str, Path)) or not path:
        return registry, tuple(roles)
    with Path(path).open("rb") as src:
        raw = src.read(262145)
    if len(raw) > 262144:
        raise ValueError("Issuer registry exceeds 256 KiB")
    rows = TypeAdapter(Annotated[list[RegistryEntry], Field(max_length=250)]).validate_json(raw)
    if len({r.cik for r in rows}) != len(rows):
        raise ValueError("Duplicate issuer CIK")
    for row in rows:
        current = registry.get(row.cik)
        if not int(row.cik) or row.symbol == "MACRO" or (current and current.symbol != row.symbol):
            raise ValueError("Invalid issuer mapping")
        registry[row.cik] = Instrument(row.symbol, row.issuer, tuple(row.aliases), row.exchange, row.currency)
        for role in row.roles:
            if role.end < role.start:
                raise ValueError("Invalid executive term")
            roles.append((role.name, row.cik, role.start, role.end))
    labels = {}
    for cik, item in registry.items():
        for label in (item.symbol, item.issuer, *item.aliases):
            if labels.setdefault(label.casefold(), cik) != cik:
                raise ValueError("A ticker or alias must belong to one issuer")
    return registry, tuple(roles)


REGISTRY, ROLES = load_registry(getattr(settings, "event_registry_file", ""))
ROLE = r"\b(ceo|cfo|chief executive(?: officer)?|chief financial officer|president|director)\b"
FILING_KINDS = {
    # Highest-impact item first. The unchanged headline keeps every disclosed item.
    "1.03": "bankruptcy",
    "4.02": "earnings",
    "2.02": "earnings",
    "5.02": "leadership",
    "1.01": "agreement",
    "7.01": "disclosure",
    "8.01": "disclosure",
}
MACRO = re.compile(
    r"^(?:federal reserve(?: board)?|fed|fomc|federal open market committee|ecb|european central bank)\b"
    r".{0,80}\b(?:issues? fomc statement|monetary policy (?:decision|statement)s?|"
    r"(?:raises?|lowers?|cuts?|maintains?|holds?|keeps?|leaves?|increases?)\b.{0,70}\brates?\b)",
    re.I,
)


def matches(text):
    found = set()
    for cik, item in REGISTRY.items():
        names = (item.issuer, *item.aliases)
        # A standalone META is also an ordinary word in headings.
        ticker = r"(?:\$|NASDAQ:\s*)META\b" if item.symbol == "META" else rf"\b{re.escape(item.symbol)}\b"
        if re.search(ticker, text) or any(re.search(rf"\b{re.escape(name)}\b", text, re.I) for name in names):
            found.add(cik)
    return found


def resolve(title, issuer=None, published=None):
    if instruction_quote(title) or re.search(
        r"\b(competitor|rival|supplier|client|partner|competes|versus|vs|logistics|preview|rumor roundup)\b"
        r"|\b(ahead of|how to|why (?:i|you)|what to expect|intel agency|intel chief|military intel)\b",
        title,
        re.I,
    ):
        return None
    bound = matches(issuer) if issuer else set()
    if issuer in REGISTRY:
        bound = {issuer}
    elif issuer == "META":
        bound = {"0001326801"}
    found = matches(title)
    if issuer and len(bound) != 1:
        return None
    if not found and published and re.search(ROLE, title, re.I):
        found = {cik for name, cik, start, end in ROLES if name in title and start <= published.date() <= end}
    combined = found | bound
    return next(iter(combined)) if len(combined) == 1 else None


def classify(title, *, official=False, issuer=None, published=None):
    if not issuer and MACRO.search(title) and not instruction_quote(title) and not matches(title):
        return dict(cik=None, symbol="MACRO", kind="macro", verification="reported")
    cik = resolve(title, issuer, published)
    if not cik:
        return None
    text = title.casefold()
    items = set(re.findall(r"\bitem (\d\.\d{2})\b", text))
    filing = next((kind for key, kind in FILING_KINDS.items() if key in items), None)
    if filing:
        amended = re.search(r"\b(?:amended|correction|(?:8-k|10-q|10-k|6-k|20-f)/a)\b", text)
        return dict(
            cik=cik, symbol=REGISTRY[cik].symbol, kind=filing, verification="correction" if amended else "filing"
        )
    if re.search(ROLE, text) and re.search(
        r"\b(appoint\w*|resign\w*|replac\w*|steps? down|names?|named|reinstat\w*|return\w*|"
        r"departure|leaves?|oust\w*|bring\b.*\bback|retires?|retirement|fired|dismiss\w*|succession)\b",
        text,
    ):
        kind = "leadership"
    elif re.search(
        r"\b(earnings|financial results|(?:revenue|quarterly|annual|full.year) outlook|guidance)\b", text
    ) and re.search(
        r"\b(rais\w*|report\w*|announc\w*|cut\w*|withdraw\w*|lower\w*|miss\w*|beat\w*|correct\w*|"
        r"misstat\w*|updat\w*|restat\w*|revis\w*|den\w*|post\w*)\b",
        text,
    ):
        kind = "earnings"
    elif re.search(r"\b(regulat\w*|antitrust|sec|ftc|fda|commission|court)\b", text) and re.search(
        r"\b(ruling|approv\w*|investigat\w*|deni\w*|block\w*|reject\w*|clear\w*|sues?|fine\w*|ban\w*)\b", text
    ):
        kind = "regulatory"
    else:
        return None
    status = "reported"
    for label, pattern in (
        ("correction", r"\b(correct\w*|amend\w*|retract\w*)\b|8-k/a"),
        ("denied", r"\b(denies|denied|denial|dismisses claims|refutes|false|not|debunks)\b"),
        ("advocacy", r"\b(backs|urges?|calls? (?:on|for)|supports?|should|advocates?|wants?)\b"),
        ("allegation", r"\b(alleg\w*|accus\w*|claims?|whistleblower)\b"),
        (
            "reported",
            r"\b(may|could|might|would|rumou?r\w*|reportedly|talks?|sources?|consider\w*|discuss\w*|plans?|expects?|expected|if)\b|\?",
        ),
    ):
        if re.search(pattern, text):
            status = label
            break
    else:
        if official and issuer and (kind != "regulatory" or re.search(r"\b(receives|granted|approved)\b", text)):
            status = "confirmed"
    return dict(cik=cik, symbol=REGISTRY[cik].symbol, kind=kind, verification=status)


def identities(result, evidence, received):
    # A new status is a material revision, even if a wire keeps the original title.
    normalized = " ".join(evidence["title"].casefold().split())
    provenance = evidence.get("provenance", {})
    filing = provenance.get("filing", {})
    effective = (
        filing.get("report_date")
        or evidence.get("effective_date")
        or (evidence.get("published_at") or received.isoformat())[:10]
    )
    group = digest([result["cik"], result["kind"], effective])
    # SEC can use the same headline for several disclosures on the same day.
    if filing.get("accession"):
        origin = digest(["EDGAR", filing["accession"]])
        return group, origin, digest([group, result["verification"], origin, normalized])
    basis = provenance.get("syndication", {})
    origin = basis.get("group_id") if basis.get("method") == "normalized_exact_text_v1" else digest(normalized)
    material = digest([group, result["verification"], origin])
    return group, origin, material

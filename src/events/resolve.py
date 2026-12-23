"""Conservative issuer and event attribution for short, noisy headlines."""

import re
from datetime import date
from dataclasses import dataclass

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
REGISTRY = {
    "0001045810": Instrument("NVDA", "NVIDIA Corporation", ("NVIDIA",)),
    "0000789019": Instrument("MSFT", "Microsoft Corporation", ("Microsoft",)),
    "0000320193": Instrument("AAPL", "Apple Inc", ("Apple Computer",)),
    "0000002488": Instrument("AMD", "Advanced Micro Devices", ()),
    "0001652044": Instrument("GOOGL", "Alphabet Inc", ("Google LLC",)),
    "0001018724": Instrument("AMZN", "Amazon.com Inc", ("Amazon.com",)),
    "0001326801": Instrument("META", "Meta Platforms", ("Facebook Inc",)),
    "0000050863": Instrument("INTC", "Intel Corporation", ("Intel",)),
}
ROLES = (
    ("Jensen Huang", "0001045810", date(2020, 1, 1), date(2025, 12, 31)),
    ("Satya Nadella", "0000789019", date(2020, 1, 1), date(2025, 12, 31)),
)
ROLE = r"\b(ceo|cfo|chief executive(?: officer)?|chief financial officer|president|director)\b"


def matches(text):
    found = set()
    for cik, item in REGISTRY.items():
        names = (item.issuer, *item.aliases)
        if re.search(rf"\b{item.symbol}\b", text) or any(
            re.search(rf"\b{re.escape(name)}\b", text, re.I) for name in names
        ):
            found.add(cik)
    return found


def resolve(title, issuer=None, published=None):
    if instruction_quote(title) or re.search(
        r"\b(competitor|rival|supplier|client|partner|competes|versus|vs|logistics|preview|rumor roundup)\b"
        r"|\b(ahead of|how to|why (?:i|you)|what to expect)\b",
        title,
        re.I,
    ):
        return None
    bound = matches(issuer) if issuer else set()
    if issuer in REGISTRY:
        bound = {issuer}
    found = matches(title)
    if issuer and len(bound) != 1:
        return None
    if not found and published and re.search(ROLE, title, re.I):
        found = {cik for name, cik, start, end in ROLES if name in title and start <= published.date() <= end}
    combined = found | bound
    return next(iter(combined)) if len(combined) == 1 else None


def classify(title, *, official=False, issuer=None, published=None):
    cik = resolve(title, issuer, published)
    if not cik:
        return None
    text = title.casefold()
    if (
        "item 5.02" in text
        or re.search(ROLE, text)
        and re.search(
            r"\b(appoint\w*|resign\w*|replac\w*|steps? down|names?|named|reinstat\w*|return\w*|"
            r"departure|leaves?|oust\w*|bring\b.*\bback|retires?|retirement|fired|dismiss\w*|succession)\b",
            text,
        )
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
        ("advocacy", r"\b(backs?|urges?|calls? (?:on|for)|supports?|should|advocates?|wants?)\b"),
        ("allegation", r"\b(alleg\w*|accus\w*|claims?|whistleblower)\b"),
        (
            "reported",
            r"\b(may|could|might|would|rumou?r\w*|reportedly|talks?|sources?|consider\w*|discuss\w*|plans?|expected|if)\b|\?",
        ),
        ("filing", r"item 5\.02"),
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
    effective = evidence.get("effective_date") or (evidence.get("published_at") or received.isoformat())[:10]
    group = digest([result["cik"], result["kind"], effective])
    basis = evidence.get("provenance", {}).get("syndication", {})
    origin = basis.get("group_id") if basis.get("method") == "normalized_exact_text_v1" else digest(normalized)
    material = digest([group, result["verification"], normalized])
    return group, origin, material

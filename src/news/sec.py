"""EDGAR submissions metadata only. An Item 5.02 filing is not proof of an appointment."""

import re
from datetime import datetime

from src.news.http import PublicFetchError, fetch_public
from src.news.sources import ArticleBatch, _article

ITEMS = {
    "1.01": "material agreement",
    "1.03": "bankruptcy or receivership",
    "2.02": "results of operations",
    "4.02": "non-reliance on financial statements",
    "5.02": "director or executive officer change or compensation",
    "7.01": "Regulation FD disclosure",
    "8.01": "other events",
}


def parse_sec(payload, *, cik, issuer):
    if str(payload["cik"]).zfill(10) != cik:
        raise PublicFetchError("SEC_CIK_MISMATCH")
    recent = payload["filings"]["recent"]
    fields = ("form", "items", "accessionNumber", "acceptanceDateTime", "reportDate")
    articles = ArticleBatch()
    articles.truncated = False
    seen = set()
    for form, items, accession, accepted, effective in zip(*(recent[k] for k in fields), strict=True):
        if form.removesuffix("/A") not in {"8-K", "10-Q", "10-K", "6-K", "20-F"}:
            continue
        if not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", accession):
            raise PublicFetchError("SEC_ACCESSION_INVALID")
        if accession in seen:
            continue
        seen.add(accession)
        if len(articles) == 200:
            articles.truncated = True
            break
        parts = [x.strip() for x in items.split(",") if x.strip() in ITEMS]
        detail = ", ".join(f"Item {i} ({ITEMS[i]})" for i in parts)
        amended = form.endswith("/A")
        action = "amended" if amended else "filed"
        title = f"{issuer} {action} Form {form}" + (f", {detail}" if detail else "")
        url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{accession}-index.htm"
        accepted_at = datetime.fromisoformat(accepted)
        if accepted_at.tzinfo is None:
            raise PublicFetchError("SEC_ACCEPTANCE_TIME_INVALID")
        row = _article(title, "", "SEC EDGAR", url, language="en")
        row["published_at"] = accepted_at
        row["filing"] = dict(
            form=form, amended=amended, items=parts, cik=cik, accession=accession, report_date=effective
        )
        articles.append(row)
    return articles


def fetch_sec(url, *, cik, issuer, user_agent, headers):
    if not valid_user_agent(user_agent):
        raise PublicFetchError("SEC_CONTACT_REQUIRED")
    response = fetch_public(
        url,
        headers={**headers, "User-Agent": user_agent, "Accept": "application/json"},
        exact=True,
        max_bytes=4_000_000,
    )
    if response.status == 304:
        return [], response
    return parse_sec(response.json(), cik=cik, issuer=issuer), response


def valid_user_agent(value):
    return bool(
        isinstance(value, str)
        and len(value) <= 180
        and value.isascii()
        and value.isprintable()
        and re.fullmatch(r".+ [^ @]+@[^ @]+\.[^ @]+", value)
    )

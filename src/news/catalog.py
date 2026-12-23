"""Exact endpoints reviewed for the opt-in starter profile. No automatic discovery or key fallback."""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from src import config
from src.news.sec import fetch_sec, valid_user_agent
from src.news.policy import SourcePolicy, source_policy
from src.news.sources import source_work, fetch_rss_source
from src.execution.policy import PolicyDenied

NVIDIA = "https://nvidianews.nvidia.com/cats/press_release.xml"
INTEL = "https://www.intc.com/news-events/press-releases/rss"
FED = "https://www.federalreserve.gov/feeds/press_all.xml"
TECHDIRT = "https://www.techdirt.com/feed/"
SEC = "https://data.sec.gov/submissions/CIK{}.json"
REVIEW = {
    FED: ("fed-v1", "https://www.federalreserve.gov/disclaimer.htm", "www.federalreserve.gov"),
    TECHDIRT: (
        "techdirt-v1",
        "https://www.techdirt.com/2011/03/28/sometimes-its-better-to-just-let-people-copy-your-content-than-deal-with-licensing/",
        "www.techdirt.com",
    ),
    SEC: ("sec-v1", "https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data", "www.sec.gov"),
}


@dataclass(frozen=True)
class Feed:
    name: str
    url: str
    issuer: str | None = None
    cik: str | None = None

    @property
    def host(self):
        return "sec.gov" if self.cik else urlsplit(self.url).hostname

    @property
    def identity(self):
        return ("sec:" if self.cik else "rss:") + self.url

    def policy(self):
        cfg = config.settings
        if self.cik and not valid_user_agent(cfg.sec_user_agent):
            raise PolicyDenied("SEC_CONTACT_REQUIRED")
        key = SEC if self.cik else self.url
        if key not in REVIEW or self.identity in cfg.news_source_policies:
            return source_policy(cfg, self.identity).require_collection()
        policy_id, terms, host = REVIEW[key]
        return SourcePolicy(
            policy_id=policy_id,
            permission_basis="operator_reviewed_permission",
            terms_url=terms,
            reviewed_at="2026-12-22T00:00:00Z",
            review_due_at="2027-12-22T00:00:00Z",
            article_hosts=[host],
            content_scope="headline",
            retention_days=30,
            zero_cost=True,
            unattended=True,
            allow_notification=True,
            daily_budget=30000 if self.cik else 144,
            minimum_interval_seconds=60 if self.cik else 600,
        ).require_collection()

    async def fetch(self, headers):
        if self.cik:
            return await source_work.arun(
                fetch_sec,
                self.url,
                issuer=self.issuer,
                cik=self.cik,
                user_agent=config.settings.sec_user_agent,
                headers=headers,
                timeout=25,
            )
        return await source_work.arun(
            fetch_rss_source, self.name, self.url, headers=headers, max_per_feed=200, timeout=25
        )


def _issuer(name):
    return 0 < len(name) <= 80 and name.isprintable() and bool(name.strip())


def _exact_url(url):
    try:
        parts = urlsplit(url)
        return bool(
            parts.scheme == "https"
            and parts.hostname
            and len(parts.hostname) <= 253
            and len(url) <= 1000
            and parts.username is None
            and parts.password is None
            and parts.port in (None, 443)
            and not parts.fragment
            and not any(ord(c) < 33 for c in url)
            and not (parts.hostname == "sec.gov" or parts.hostname.endswith(".sec.gov"))
        )
    except ValueError:
        return False


def catalog():
    """Only configured CIKs contact EDGAR. Issuer candidates require separate exact policy approval."""
    cfg = config.settings
    feeds = []
    for cik, issuer in cfg.sec_issuers.items():
        if re.fullmatch(r"[0-9]{1,10}", cik) and int(cik) and _issuer(issuer):
            feeds.append(Feed("SEC EDGAR · " + issuer, SEC.format(cik.zfill(10)), issuer, cik.zfill(10)))
    for issuer, url in {"NVIDIA": NVIDIA, "Intel": INTEL, **cfg.issuer_feeds}.items():
        if _issuer(issuer) and _exact_url(url) and url not in REVIEW:
            feeds.append(Feed(issuer, url, issuer))
    feeds.extend([Feed("Federal Reserve", FED), Feed("Techdirt", TECHDIRT)])
    return list({feed.identity: feed for feed in feeds}.values())

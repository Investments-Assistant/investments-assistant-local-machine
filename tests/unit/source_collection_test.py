"""Public feed and quote contracts. No external connection or private data required."""

from unittest.mock import Mock, MagicMock

import httpx
import pytest
from pydantic import ValidationError

from src import config
from src.news import sec, http, quotes, runtime, sources
from src.config import Settings
from src.news.policy import SourcePolicy
from src.news.catalog import FED, INTEL, NVIDIA, TECHDIRT, catalog
from src.news.registry import parse_feed
from src.execution.policy import PolicyDenied
from tests.news_policy_fixture import news_policy_fixture

pytestmark = pytest.mark.unit

CIK = "0001045810"
IEX = {
    "quotes": {
        "NVDA": {
            "t": "2026-03-19T13:49:01.123456789Z",
            "ax": "V",
            "bx": "V",
            "ap": 123.51,
            "bp": 123.50,
            "as": 3,
            "bs": 4,
        }
    }
}


def filings():
    return {
        "cik": 1045810,
        "filings": {
            "recent": {
                "form": ["8-K/A", "8-K", "8-K", "4"],
                "items": ["5.02,9.01", "2.02,5.02", "2.02,5.02", ""],
                "accessionNumber": [
                    "0001045810-26-000099",
                    "0001045810-26-000098",
                    "0001045810-26-000098",
                    "0001045810-26-000097",
                ],
                "acceptanceDateTime": ["2026-11-25T18:30:40.000Z"] + ["2026-11-23T13:55:00.000Z"] * 3,
                "reportDate": ["2026-11-22"] * 4,
            }
        },
    }


@pytest.fixture
def cfg(monkeypatch):
    cfg = Settings(
        _env_file=None,
        offline=False,
        sec_issuers={CIK: "NVIDIA"},
        sec_user_agent="",
        iex_owner_user_id="owner",
        alpaca_api_key="",
        alpaca_secret_key="",
        iex_symbols=["NVDA"],
        iex_zero_cost_entitled=False,
        news_source_policies={},
    )
    monkeypatch.setattr(config, "settings", cfg)
    return cfg


def test_catalog_requires_current_rights_and_identified_sec_contact(cfg, monkeypatch):
    cfg.issuer_feeds = {"Injected": "https://user:pw@private.invalid/", "Empty": "http://fixture.invalid"}
    feeds = {f.url: f for f in catalog()}
    assert len(feeds) == 5
    for url in NVIDIA, INTEL:
        with pytest.raises(PolicyDenied, match="SOURCE_PERMISSION_REQUIRED"):
            feeds[url].policy()
    for url in TECHDIRT, FED:
        assert feeds[url].policy().content_scope == "headline"
        assert feeds[url].policy().allow_notification
    sec_feed = next(f for f in feeds.values() if f.cik)
    with pytest.raises(PolicyDenied, match="SEC_CONTACT_REQUIRED"):
        sec_feed.policy()
    cfg.sec_user_agent = "Operator fixture@example.invalid"
    assert sec_feed.policy().minimum_interval_seconds == 60
    assert sec_feed.host == "sec.gov"
    for contact in ["no-email", "bad\r\n account@example.invalid"]:
        with pytest.raises(http.PublicFetchError, match="SEC_CONTACT_REQUIRED"):
            sec.fetch_sec(sec_feed.url, cik=CIK, issuer="NVIDIA", user_agent=contact, headers={})


@pytest.mark.parametrize(
    "overrides,code",
    [
        ({"zero_cost": False}, "ZERO_COST_UNVERIFIED"),
        ({"unattended": False}, "AUTOMATION_PERMISSION_REQUIRED"),
    ],
)
def test_review_does_not_assume_cost_or_analysis(overrides, code):
    with pytest.raises(PolicyDenied, match=code):
        SourcePolicy(**news_policy_fixture(**overrides)).require_collection()
    with pytest.raises(ValidationError):
        SourcePolicy(**news_policy_fixture(daily_budget=0))


async def test_sec_uses_one_metadata_request_no_document_download(cfg, monkeypatch):
    cfg.sec_user_agent = "Operator fixture@example.invalid"
    feed = next(f for f in catalog() if f.cik)
    response = Mock(status=200)
    response.json.return_value = filings()
    transport = Mock(return_value=response)
    monkeypatch.setattr(sec, "fetch_public", transport)
    articles, _ = await feed.fetch({"If-None-Match": "before"})
    assert len(articles) == 2
    assert articles[0]["filing"]["amended"]
    assert articles[1]["filing"]["items"] == ["2.02", "5.02"]
    assert "Item 5.02" in articles[1]["title"]
    assert articles[1]["published_at"].isoformat() == "2026-11-23T13:55:00+00:00"
    assert articles[0]["url"].endswith("/1045810/000104581026000099/0001045810-26-000099-index.htm")
    transport.assert_called_once_with(
        "https://data.sec.gov/submissions/CIK0001045810.json",
        headers={"User-Agent": cfg.sec_user_agent, "If-None-Match": "before", "Accept": "application/json"},
        exact=True,
        max_bytes=4_000_000,
    )
    response.status = 304
    assert await feed.fetch({}) == ([], response)


@pytest.mark.parametrize(
    "field, bad", [("acceptanceDateTime", "2026-12-01T22:00:00"), ("accessionNumber", "../../other"), ("cik", 39)]
)
def test_invalid_filing_evidence_rejected(field, bad):
    packet = filings()
    if field == "cik":
        packet[field] = bad
    else:
        packet["filings"]["recent"][field][0] = bad
    with pytest.raises(http.PublicFetchError):
        sec.parse_sec(packet, cik=CIK, issuer="NVIDIA")


def test_only_approved_endpoints_and_bytes(monkeypatch):
    with pytest.raises(ValueError, match="RSS_BYTES_REQUIRED"):
        parse_feed("https://example.invalid")
    conn = MagicMock()
    conn.getresponse.return_value.status = 302
    endpoint = Mock(return_value=conn)
    monkeypatch.setattr(http, "PinnedHTTPSConnection", endpoint)
    with pytest.raises(http.PublicFetchError, match="NO_ZERO_COST"):
        http.fetch_public("https://newsapi.org/v2/everything")
    endpoint.assert_not_called()
    with pytest.raises(http.PublicFetchError, match="SOURCE_REDIRECT_NOT_APPROVED"):
        http.fetch_public(NVIDIA, exact=True)
    conn.request.assert_called_once()


def test_gap_markers_keep_last_known_publication_time(monkeypatch):
    entries = b"""<rss version="2.0"><channel>
    <item><title>Results</title><link>https://www.intc.com/news/1</link>
    <pubDate>Wed, 18 Mar 2026 10:00:00 GMT</pubDate></item>
    <item><title>Prior</title><link>https://www.intc.com/news/0</link></item></channel></rss>"""
    monkeypatch.setattr(sources, "fetch_public", lambda *a, **kw: http.PublicResponse(200, entries, {}, INTEL))
    batch, _ = sources.fetch_rss_source("Intel", INTEL, max_per_feed=1)
    first = runtime._coverage(batch, {}, 200)
    assert first["gap"] == "truncated"
    assert first["last_published"] == "2026-03-18T10:00:00+00:00"
    assert runtime._coverage([], first, 304) == first
    assert runtime._coverage([], first, 200)["gap"] == "empty"
    assert runtime._coverage([{"url": "other"}], first, 200)["gap"] == "no_overlap"


def test_restricted_iex_scope_rejects_unknown_cost_owner_credentials_symbols(cfg):
    with pytest.raises(PolicyDenied, match="IEX_FREE_ENTITLEMENT_REQUIRED"):
        quotes.iex_scope("owner")
    cfg.iex_zero_cost_entitled = True
    with pytest.raises(PolicyDenied, match="IEX_FREE_ENTITLEMENT_REQUIRED"):
        quotes.iex_scope("other")
    with pytest.raises(PolicyDenied, match="IEX_CREDENTIALS_REQUIRED"):
        quotes.iex_scope("owner")
    cfg.alpaca_api_key = cfg.alpaca_secret_key = "synthetic"
    cfg.iex_symbols = ["AAPL&feed=sip"]
    with pytest.raises(PolicyDenied, match="IEX_SYMBOLS_REQUIRED"):
        quotes.iex_scope("owner")
    cfg.offline = True
    with pytest.raises(PolicyDenied, match="OFFLINE"):
        quotes.iex_scope("owner")


def test_iex_single_venue_closed_market_and_invalid_data():
    rows = quotes.parse_iex(IEX, ["NVDA"])
    assert rows[0].session == "regular"
    assert rows[0].venue == "IEX" and rows[0].ask_size == 3
    with pytest.raises(http.PublicFetchError, match="IEX_INCOMPLETE"):
        quotes.parse_iex(IEX, ["NVDA", "MSFT"])
    fields = IEX["quotes"]["NVDA"]
    for change in ({"ax": "X"}, {"bp": 124}, {"t": None}):
        with pytest.raises(http.PublicFetchError):
            quotes.parse_iex({"quotes": {"NVDA": fields | change}}, ["NVDA"])
    closed = quotes.parse_iex({"quotes": {"NVDA": fields | {"t": "2026-03-22T13:49:00Z"}}}, ["NVDA"])
    assert closed[0].session == "closed"


@pytest.mark.parametrize(
    "status,expected",
    [
        (200, None),
        (200, "IEX_RESPONSE_TOO_LARGE"),
        (200, "IEX_ENCODING_UNSUPPORTED"),
        (429, "IEX_HTTP_429"),
        (403, "IEX_HTTP_403"),
        (402, "IEX_HTTP_402"),
        (302, "IEX_HTTP_302"),
    ],
)
async def test_iex_never_falls_through_to_paid_feed(cfg, monkeypatch, status, expected):
    cfg.iex_zero_cost_entitled = True
    cfg.alpaca_api_key = cfg.alpaca_secret_key = "synthetic"

    def handler(request):
        assert request.url.host == "data.alpaca.markets"
        assert dict(request.url.params) == {"symbols": "NVDA", "feed": "iex"}
        if expected == "IEX_RESPONSE_TOO_LARGE":
            return httpx.Response(200, content=b" " * 65537)
        if expected == "IEX_ENCODING_UNSUPPORTED":
            return httpx.Response(200, content=b"", headers={"Content-Encoding": "unsupported"})
        return httpx.Response(status, json=IEX, headers={"Retry-After": "900"})

    real_client = httpx.AsyncClient

    def make_client(**kwargs):
        assert kwargs["trust_env"] is kwargs["follow_redirects"] is False
        return real_client(**kwargs, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(httpx, "AsyncClient", make_client)
    if expected:
        with pytest.raises(http.PublicFetchError, match=expected) as exc:
            await quotes.fetch_iex("owner")
        if status != 200:
            assert exc.value.retry_after == 900
    else:
        assert (await quotes.fetch_iex("owner"))[0].symbol == "NVDA"

"""No owner configuration or provider traffic is needed for these checks."""

from types import SimpleNamespace
from collections import deque
from unittest.mock import Mock
from concurrent.futures import ThreadPoolExecutor

import pytest

from src.news import sources, registry
from src.tools import forex, yahoo, portfolio, market_data
from src.research import history

pytestmark = pytest.mark.unit


def test_response_cannot_be_interpreted_as_a_file_name(tmp_path):
    fixture = tmp_path / "feed.xml"
    fixture.write_bytes(b"<rss><channel><item><title>Local only</title></item></channel></rss>")
    with pytest.raises(ValueError, match="INVALID_RSS_DOCUMENT"):
        registry.parse_feed(bytes(fixture))
    assert registry.parse_feed(fixture.read_bytes()).entries[0].title == "Local only"


async def test_batch_helpers_require_review_and_deny_redirects(monkeypatch, force_development_env):
    force_development_env.news_source_policies = {}
    fetch = Mock(return_value=SimpleNamespace(text="<div></div>"))
    monkeypatch.setattr(sources, "fetch_public", fetch)
    assert await sources.fetch_all() == []
    fetch.assert_not_called()
    target = sources._SCRAPE_TARGETS[0]
    review = Mock()
    review.return_value.require_collection.return_value.transport = "public_https"
    monkeypatch.setattr(sources, "source_policy", review)
    await sources.fetch_scraped(targets=[target])
    review.assert_called_once_with(force_development_env, "scrape:" + target[1])
    assert fetch.call_count == 1
    assert fetch.call_args.kwargs["exact"] is True


@pytest.fixture
def synthetic_yahoo(monkeypatch, force_development_env):
    force_development_env.yahoo_market_data_enabled = force_development_env.yahoo_historical_data_enabled = True
    monkeypatch.setattr(market_data, "get_settings", lambda: force_development_env)
    monkeypatch.setattr(history, "get_settings", lambda: force_development_env)
    monkeypatch.setattr(yahoo, "_reads", deque())
    sdk = Mock(side_effect=RuntimeError("fixture failure"))
    monkeypatch.setattr(history.yf, "Ticker", sdk)
    monkeypatch.setattr(history.yf, "Search", sdk)
    return sdk


def test_bad_symbol_batches_and_search_never_contact_sdk(synthetic_yahoo):
    for batch in (None, [], ["AAPL"] * 21, "AAPL", ["AAPL", "x" * 33], [["AAPL"]], ["AAA?token=x"]):
        assert market_data.get_stock_data(batch)["error_code"] == "YAHOO_INVALID_SYMBOL_BATCH"
        with pytest.raises(ValueError, match="YAHOO_INVALID_SYMBOL_BATCH"):
            history.load_history(batch, "2024-01-01", "2024-02-01", "USD")
    assert forex.get_forex_rates(["EUR/USD"] * 21)["error_code"] == "YAHOO_INVALID_SYMBOL_BATCH"
    assert forex.get_forex_data(["EUR/USD", "EUR/USD?extra"])["error_code"] == "YAHOO_INVALID_SYMBOL_BATCH"
    assert market_data.search_ticker("x" * 101)["error_code"] == "YAHOO_INVALID_QUERY"
    assert market_data.get_options_chain(["AAPL"])["error_code"] == "YAHOO_INVALID_SYMBOL_BATCH"
    assert not yahoo._reads
    synthetic_yahoo.assert_not_called()


def test_failed_calls_consume_shared_quota(monkeypatch, synthetic_yahoo):
    monkeypatch.setattr(yahoo, "MINUTE_LIMIT", 3)
    assert market_data.get_stock_data(["SPYL.DE"])["SPYL.DE"]["available"] is False
    assert forex.get_forex_rates(["EUR/USD"])["rates"]["EUR/USD"]["available"] is False
    assert synthetic_yahoo.call_count == 2
    assert market_data.search_ticker("AAPL")["error_code"] == "YAHOO_LOCAL_BUDGET_EXHAUSTED"
    assert portfolio._enrich_position({"symbol": "AAPL"}) == {"symbol": "AAPL"}
    with pytest.raises(ValueError, match="YAHOO_LOCAL_BUDGET_EXHAUSTED"):
        history.load_history(["AAPL"], "2024-01-01", "2024-02-01", "USD")
    assert synthetic_yahoo.call_count == 2


def test_concurrent_reservations_and_rolling_limits(monkeypatch, synthetic_yahoo):
    monkeypatch.setattr(yahoo, "MINUTE_LIMIT", 2)
    monkeypatch.setattr(yahoo, "DAY_LIMIT", 3)
    now = 0
    monkeypatch.setattr(yahoo, "time", SimpleNamespace(monotonic=lambda: now))
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(yahoo.charge, [1] * 8))
    assert results.count(None) == 2
    assert results.count("YAHOO_LOCAL_BUDGET_EXHAUSTED") == 6
    now = 60
    assert yahoo.charge(1) is None
    assert yahoo.charge(1) == "YAHOO_LOCAL_BUDGET_EXHAUSTED"
    now = 86400
    assert yahoo.charge(2) is None
    synthetic_yahoo.assert_not_called()

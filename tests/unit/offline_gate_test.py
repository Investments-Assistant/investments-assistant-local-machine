from types import SimpleNamespace

import pytest

from src import config
from src.tools import forex, portfolio, market_data
from src.expenses import runtime
from src.research import history
from src.tools.brokers import ibkr, alpaca, binance, coinbase


async def test_offline_wins_over_individual_permissions(monkeypatch, force_development_env):
    settings = force_development_env
    settings.offline = True
    settings.yahoo_market_data_enabled = settings.yahoo_historical_data_enabled = settings.bank_sync_enabled = True
    assert config.settings is settings
    monkeypatch.setattr(market_data, "get_settings", lambda: settings)
    monkeypatch.setattr(history, "get_settings", lambda: settings)
    assert not runtime.configured()
    for module in (alpaca, binance, coinbase):
        account = SimpleNamespace(id="a", user_id="u", broker=module.__name__.split(".")[-1], config={"enabled": True})
        assert module._config(account) == {}
    with pytest.raises(ValueError, match="OFFLINE"):
        await ibkr._connect_selected(None, {}, "")
    assert forex.get_forex_rates()["error_code"] == "OFFLINE"
    assert market_data.get_stock_data(["NVDA"])["error_code"] == "OFFLINE"
    assert portfolio._enrich_position({"symbol": "NVDA"}) == {"symbol": "NVDA"}
    with pytest.raises(ValueError, match="OFFLINE"):
        history.load_history(["NVDA"], "", "", "")

"""No provider credentials or network. A synthetic transport exercises the normal budget."""

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.expenses import runtime
from src.expenses.providers import GoCardless, ProviderError
from src.news.source_models import SourceBudget


@pytest.mark.parametrize("status", [200, 402, 429])
async def test_manual_requests_share_a_durable_paid_access_gate(db_session, force_development_env, monkeypatch, status):
    calls = []

    class LocalResponse(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            calls.append(request.url.host)
            return httpx.Response(
                status, json={"access": "fixture", "access_expires": 300}, headers={"Retry-After": "120"}
            )

    cfg = force_development_env
    cfg.bank_credentials_key = "synthetic"
    cfg.bank_sync_enabled = True
    cfg.bank_daily_requests = 0
    cfg.bank_unmetered_zero_cost = False
    monkeypatch.setattr(
        runtime,
        "async_session",
        async_sessionmaker(db_session.bind, expire_on_commit=False, join_transaction_mode="create_savepoint"),
    )
    provider = GoCardless(transport=LocalResponse())

    async def request():
        return await provider.token({"refresh": "test"})

    with pytest.raises(ProviderError, match="BANK_ACCESS_NOT_AUTHORIZED"):
        await request()
    cfg.bank_unmetered_zero_cost = True
    with pytest.raises(ProviderError, match="BANK_ACCESS_NOT_AUTHORIZED"):
        await request()
    cfg.bank_daily_requests = 1 if status == 200 else 4
    if status == 200:
        assert (await request())["access"] == "fixture"
    else:
        with pytest.raises(
            ProviderError, match="PROVIDER_ACCESS_REQUIRES_DECISION" if status == 402 else "PROVIDER_RATE_LIMIT"
        ):
            await request()
    with pytest.raises(ProviderError, match="PROVIDER_RATE_LIMIT"):
        await request()
    assert calls == ["bankaccountdata.gocardless.com"]
    row = await db_session.get(SourceBudget, calls[0])
    assert row.used == 1 and (row.next_request.year == 9999) == (status == 402)
    cfg.offline = True
    with pytest.raises(ProviderError, match="BANK_ACCESS_NOT_AUTHORIZED"):
        await request()
    assert len(calls) == 1

"""Queue fairness, retry timing and isolation without touching external systems."""

import json
from types import SimpleNamespace
import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from apscheduler.triggers.cron import CronTrigger

from src.web import chat_socket as chat
from src.news import traffic
from src.news.http import PublicFetchError
from src.operations import runner
from src.inference.budget import InferenceGate, assessment_priority


def test_pull_limits_reserve_before_dispatch_and_release_after_errors(monkeypatch):
    cfg = SimpleNamespace(measured_wan_mbps=1, offline=False)
    monkeypatch.setattr(traffic, "settings", cfg)
    monkeypatch.setattr(traffic, "disk_status", lambda: {"paused": False})
    clock = [100]
    monkeypatch.setattr(traffic, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    pool = traffic.PullBudget()
    assert pool.limit() == 75000
    with pool.pull("iex", 1000) as first:
        with (
            pool.pull("public", 50000),
            pytest.raises(PublicFetchError, match="HOUSEHOLD_PULL_BUDGET"),
            pool.pull("imap", 10),
        ):
            pytest.fail("Third transfer admitted")
        with pytest.raises(PublicFetchError, match="HOUSEHOLD_PULL_BUDGET"), pool.pull("sec", 74001):
            pytest.fail("Exceeded household ceiling")
        first.received = 850
    with pytest.raises(OSError), pool.pull("sec", 65000) as interrupted:
        interrupted.received = 400
        raise OSError
    assert pool.status()["active"] == 0
    assert pool.status()["reserved_or_used"] == 1250
    assert pool.status()["received"] == {"iex": 850, "sec": 400}
    clock[0] += 60
    assert pool.status()["reserved_or_used"] == 0
    cfg.offline = True
    with pytest.raises(PublicFetchError, match="BACKGROUND_PULL_DISABLED"), pool.pull("imap", 1):
        pytest.fail("Offline I/O")


async def test_alternate_assessments_and_fifo_chat_even_on_cancel():
    gate = InferenceGate(capacity=5)
    order = []

    async def turn(index, urgent):
        assessment_priority.set(urgent)
        async with gate:
            order.append(index)

    async with gate:
        tasks = [asyncio.create_task(turn(i, i > 1)) for i in range(4)]
        await asyncio.sleep(0)
    await asyncio.gather(*tasks)
    assert order == [2, 0, 3, 1]
    async with gate:
        task = asyncio.create_task(turn(4, False))
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not gate._admitted
    async with gate:
        assert gate._admitted == 1


def test_strict_chat_transport_and_rolling_limits(monkeypatch):
    cfg = SimpleNamespace(max_chat_message_chars=5)
    monkeypatch.setattr(chat, "settings", cfg)
    assert chat.parse_message(" NVDA") == "NVDA"
    assert chat.parse_message(json.dumps({"message": "MSFT"})) == "MSFT"
    for message in ["", "ABCDEF", "[]", '{"message":2}', "界" * 66000]:
        with pytest.raises(ValueError):
            chat.parse_message(message)
    now = [0]
    monkeypatch.setattr(chat, "time", SimpleNamespace(monotonic=lambda: now[0]))
    queue = chat.HouseholdQueue()
    assert [queue.retry_after("one") for _ in range(12)] == [0] * 12
    assert queue.retry_after("one") > 0
    assert not queue.retry_after("two")
    now[0] += 61
    assert not queue.retry_after("one")
    queue.admitted["one"] = now[0]
    assert queue.retry_after("one") == 5
    queue.admitted.update({str(i): now[0] for i in range(7)})
    assert queue.retry_after("two") == 5


async def test_retry_busy_revalidation_and_queue_release(monkeypatch):
    from fastapi import HTTPException

    queue = chat.HouseholdQueue()
    monkeypatch.setattr(chat, "queue", queue)
    monkeypatch.setattr(chat, "websocket_principal", lambda _: None)
    ws = SimpleNamespace(send_json=AsyncMock(), cookies={})
    with pytest.raises(HTTPException):
        await chat._respond(ws, None, "demo", "hello")
    assert queue.stats()["admitted"] == 0
    queue.admitted["demo"] = 0
    await chat._respond(ws, None, "demo", "hello")
    assert ws.send_json.await_args.args[0]["retry_after"] == 5
    queue.admitted.clear()
    await chat._respond(ws, None, "demo", "halt my automation")
    assert ws.send_json.await_args_list[-2].args[0]["control"] == "halt"


async def test_lisbon_preview_uses_actual_trigger_and_lease_across_dst(monkeypatch):
    from src.scheduler import jobs

    assert runner.enabled({"monitoring_enabled": True}, "weekly_report")
    assert not runner.enabled({"monitoring_enabled": True, "report_enabled": None}, "weekly_report")
    assert not runner.enabled({"scan_enabled": 1}, "market_scan")
    assert not runner.enabled(None, "market_scan")
    now = datetime(2026, 3, 28, 12, tzinfo=UTC)
    lease = SimpleNamespace(name="weekly_report", lease_until=now, next_due=now)
    session = SimpleNamespace(scalars=AsyncMock(return_value=[lease]))
    job = SimpleNamespace(
        next_run_time=now.replace(day=22, hour=18), trigger=CronTrigger(day_of_week=6, hour=18, timezone="UTC")
    )
    monkeypatch.setattr(jobs.scheduler, "get_job", lambda _: job)
    prefs = {"report_enabled": True}
    preview = await runner.preview(session, "one", prefs, now)
    assert preview["weekly_report"] == "2026-03-29T19:00:00+01:00"
    assert preview["market_scan"] == "disabled"
    lease.next_due = datetime(2026, 10, 25, 11, tzinfo=UTC)
    assert (await runner.preview(session, "one", prefs, now))["weekly_report"] == "2026-10-25T18:00:00+00:00"
    monkeypatch.setattr(jobs.scheduler, "get_job", lambda _: None)
    assert (await runner.preview(session, "one", prefs, now))["weekly_report"] == "scheduler inactive"

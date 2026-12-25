"""Time the actual Chromium, scheduler, PostgreSQL and CPU GGUF path with in-memory Discord."""

import os
import sys
import json
import math
import uuid
import socket
import asyncio
import hashlib
import logging
from pathlib import Path
from datetime import UTC, datetime, timedelta

import httpx
import uvicorn
from sqlalchemy import select
from playwright.async_api import async_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def stats(values):
    values = sorted(values)
    return dict(p50=values[math.ceil(0.5 * len(values)) - 1], p95=values[math.ceil(0.95 * len(values)) - 1])


async def run():
    from src.agent import clients

    real_factory = clients.create_llm_client
    from src import config
    from tests.e2e import fixture_server as server
    from src.events import discord
    from src.db.models import User, NewsRevision
    from src.db.database import async_session
    from src.news.policy import SourcePolicy
    from src.events.models import Finding
    from src.news.ingestion import ingest_articles
    from src.events.assessment import interpret
    from src.events.discord_models import DiscordDelivery
    from src.execution.event_models import EventDecision
    from src.execution.broker_submission import BrokerSubmissionJournal
    from src.agent.clients.llama_cpp_client import UnavailableLocalClient

    await BrokerSubmissionJournal(async_session)._fixture()
    name = "timing-" + uuid.uuid4().hex[:12]
    os.environ["BROWSER_FIXTURE_USERS"] = name
    clients.create_llm_client = real_factory
    model = Path("models/qwen2.5-1.5b-instruct-q4_k_m.gguf")
    config.settings.llm_model_path = str(model.resolve())
    config.settings.offline = False
    config.settings.ibkr_enabled = False
    config.settings.event_broker_grants_file = ""
    config.settings.iex_owner_user_id = ""
    config.settings.yahoo_market_data_enabled = False
    sent = {}
    errors = []

    def audit(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple) and args[1][0] not in ("127.0.0.1", "::1"):
            errors.append("nonlocal socket")
            raise OSError("Only loopback is permitted")

    sys.addaudithook(audit)

    def accept(request):
        item = json.loads(request.content)["content"]
        key = item.split("https://example.org/")[1].split(">")[0]
        sent.setdefault(key, datetime.now(UTC))
        return httpx.Response(200, json={"id": "123456789012345678"})

    deliver = discord.deliver_due

    async def deliver_due():
        await deliver(transport=httpx.MockTransport(accept))

    discord.deliver_due = deliver_due
    logging.getLogger("apscheduler").setLevel(logging.ERROR)
    await interpret(dict(primary="NVIDIA raises guidance", verification="confirmed", kind="earnings"))
    now = datetime.now(UTC)
    policy = SourcePolicy(
        policy_id="simulation",
        permission_basis="operator_reviewed_permission",
        terms_url="https://example.org/license",
        reviewed_at=now - timedelta(days=1),
        review_due_at=now + timedelta(days=1),
        article_hosts=["example.org"],
        content_scope="headline",
        zero_cost=True,
        unattended=True,
        allow_notification=True,
        retention_days=1,
    )
    config.settings.news_source_policies = {"rss:https://example.org/feed": policy.model_dump(mode="json")}
    headlines = [
        "NVIDIA raises guidance",
        "NVIDIA cuts guidance",
        "NVIDIA announces quarterly earnings",
        "NVIDIA names a new CFO",
        "NVIDIA appoints a new CEO",
    ]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(sock.getsockname()[1])
        app = uvicorn.Server(uvicorn.Config(server.app, log_level="error", access_log=False))
        task = asyncio.create_task(app.serve(sockets=[sock]))
        try:
            while not app.started:
                if task.done():
                    await task
                    raise RuntimeError("Server startup failed")
                await asyncio.sleep(0.05)
            async with async_session.begin() as session:
                user = await session.scalar(select(User).where(User.username == name))
                user.preferences = {"monitoring_enabled": True, "event_watchlist": ["NVDA"]}
                await discord.configure(
                    session, user.id, "https://discord.com/api/webhooks/123456789012345678/" + "demo" * 12
                )
            async with async_playwright() as driver:
                browser = await driver.chromium.launch()
                page = await browser.new_page(viewport={"width": 1440, "height": 1800}, service_workers="block")
                page.on("pageerror", lambda e: errors.append(type(e).__name__))

                async def local(route):
                    if route.request.url.startswith(url + "/"):
                        await route.continue_()
                    else:
                        errors.append("external browser request")
                        await route.abort()

                await page.route("**/*", local)
                await page.goto(url + "/login")
                await page.fill("#username", name)
                await page.fill("#password", "fixture-browser-password")
                await page.get_by_role("button", name="Sign in").click()
                await page.wait_for_url(url + "/")
                await page.click("#monitor-tab")
                await page.wait_for_function(
                    "document.querySelector('#monitor-health').innerText.includes('Monitoring on')"
                )
                # Observe browser frames, not API response time. Keep first rendering per revision.
                await page.evaluate("""() => {
                  window.receipts={};
                  const observer=new MutationObserver(() => requestAnimationFrame(() => {
                    for (const card of document.querySelectorAll('.monitor-event')) {
                      const headline = card.querySelector('h3');
                      const r = headline.getBoundingClientRect();
                      if (r.bottom < innerHeight && r.top >= 0 && card.innerText.includes('Synthetic issuer') &&
                          document.elementFromPoint(r.left + 5, r.top + 5) === headline)
                        window.receipts[card.dataset.revision] ??= Date.now();
                    }
                  }));
                  observer.observe(document.querySelector('#monitor-events'),{childList:true});
                }""")
                samples = []
                for start in range(0, 101, 5):
                    if start == 100:
                        clients.create_llm_client = UnavailableLocalClient
                    batch = [
                        dict(
                            title=headlines[i % 5] + f" in scenario {i}",
                            source="Synthetic issuer",
                            url=f"https://example.org/{i}",
                            published_at=datetime.now(UTC) - timedelta(seconds=3),
                        )
                        for i in range(start, min(101, start + 5))
                    ]
                    async with async_session.begin() as session:
                        count = await ingest_articles(
                            batch,
                            db_session=session,
                            source_policy=policy,
                            source_identity="rss:https://example.org/feed",
                            issuer="NVIDIA",
                            official=True,
                        )
                        assert count == len(batch)
                    async with asyncio.timeout(80):
                        while True:
                            await asyncio.sleep(0.3)
                            visible = await page.evaluate("window.receipts")
                            async with async_session() as session:
                                rows = (
                                    await session.execute(
                                        select(Finding, NewsRevision.evidence, DiscordDelivery, EventDecision)
                                        .join(NewsRevision, NewsRevision.id == Finding.revision_id)
                                        .join(DiscordDelivery, DiscordDelivery.revision_id == Finding.revision_id)
                                        .join(EventDecision, EventDecision.revision_id == Finding.revision_id)
                                        .where(
                                            Finding.user_id == user.id,
                                            DiscordDelivery.user_id == user.id,
                                            EventDecision.user_id == user.id,
                                            EventDecision.decided_at.is_not(None),
                                            DiscordDelivery.state == "delivered",
                                            Finding.ready_at.is_not(None),
                                        )
                                    )
                                ).all()
                            if len(rows) == len(visible) == start + count:
                                break
                    samples = []
                    for f, e, d, decision in rows:
                        key = e["url"].split("/")[-1]
                        first = f.received_at

                        def seconds(at, received=first):
                            return round((at - received).total_seconds(), 4)

                        assert f.assessment["evidence_ids"][0] == f.revision_id
                        assert not decision.order
                        assert f.assessment["changed"] == e["title"]
                        samples.append(
                            dict(
                                index=int(key),
                                revision=f.revision_id,
                                source=e["source"],
                                headline=e["title"],
                                event=f.event_id,
                                alert=f.alert_id,
                                assessment=f.assessment["outcome"],
                                reason=f.assessment["reason"],
                                decision=decision.reason,
                                publication=e["published_at"],
                                receipt=first.isoformat(),
                                publication_lag=-seconds(datetime.fromisoformat(e["published_at"])),
                                visible=seconds(datetime.fromtimestamp(visible[f.revision_id] / 1000, UTC)),
                                queue=seconds(f.leased_at),
                                local=seconds(f.ready_at),
                                attempt=seconds(sent[key]),
                                ack=seconds(d.acknowledged_at),
                                send_to_ack=round((d.acknowledged_at - sent[key]).total_seconds(), 5),
                            )
                        )
                    samples.sort(key=lambda r: r["index"])
                    Path(".qa/event-samples.json").write_text(json.dumps(samples, indent=2))
                    print(len(samples), samples[-1]["local"], flush=True)
                await browser.close()
        finally:
            app.should_exit = True
            await task
            real_factory()._llm.close()
    warmed = samples[:-1]
    result = {
        name: stats([s[name] for s in warmed])
        for name in ("publication_lag", "visible", "queue", "local", "attempt", "ack", "send_to_ack")
    }
    with model.open("rb") as file:
        result.update(
            host="WSL2 CPU4",
            model_sha256=hashlib.file_digest(file, "sha256").hexdigest(),
            events=len(warmed),
            burst=5,
            abstentions=sum(s["assessment"] == "abstain" for s in warmed),
            timeouts=sum(s["reason"] in ("QUEUE_DEADLINE_OR_CLOCK", "MODEL_TIMEOUT") for s in warmed),
            invalid=sum(s["reason"] == "MODEL_UNAVAILABLE_OR_INVALID" for s in warmed),
            missing=100 - len(warmed),
            missed_deadlines={
                field: sum(s[field] > limit for s in warmed)
                for field, limit in (("visible", 2), ("attempt", 5), ("local", 60))
            },
            unavailable=samples[-1],
            errors=errors,
        )
    print(json.dumps(result, indent=2))
    Path(".qa/event-timing.json").write_text(json.dumps(result, indent=2))
    assert not errors and result["missing"] == result["invalid"] == result["timeouts"] == 0
    assert samples[-1]["reason"] == "MODEL_UNAVAILABLE_OR_INVALID" and samples[-1]["assessment"] == "abstain"
    assert all(0 <= result[k]["p95"] <= limit for k, limit in dict(visible=2, local=60, attempt=5).items())


if __name__ == "__main__":
    asyncio.run(run())

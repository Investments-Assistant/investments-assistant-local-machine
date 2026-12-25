"""Local-only HTTP and WebSocket burst, real disposable DB and PDF, deterministic model."""

import os
import sys
import json
import math
import time
import uuid
import socket
import asyncio
import logging
from pathlib import Path
import resource
import tempfile
from contextlib import AsyncExitStack

import httpx
import uvicorn
from websockets.asyncio.client import connect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def percentile(values):
    return round(sorted(values)[math.ceil(len(values) * 0.95) - 1], 2)


async def measure(url, app):
    users = ["house-" + uuid.uuid4().hex[:12] for _ in range(10)]
    os.environ["BROWSER_FIXTURE_USERS"] = ",".join(users)
    from tests.e2e import fixture_server as server

    async with AsyncExitStack() as stack:
        server.config.settings.reports_dir = stack.enter_context(tempfile.TemporaryDirectory())
        clients = []
        streams = []
        halts = []
        waits = []

        async def open_chat(http):
            cookie = "; ".join(k + "=" + v for k, v in http.cookies.items())
            return await stack.enter_async_context(
                connect(
                    url.replace("http:", "ws:") + "/ws/chat/" + str(uuid.uuid4()),
                    origin=url,
                    additional_headers={"Cookie": cookie},
                    proxy=None,
                )
            )

        async with asyncio.timeout(25):
            while not app.started:
                await asyncio.sleep(0.05)
        for user in users:
            http = await stack.enter_async_context(httpx.AsyncClient(base_url=url, timeout=10, trust_env=False))
            (
                await http.post("/api/auth/login", json=dict(username=user, password="fixture-browser-password"))
            ).raise_for_status()
            http.headers["X-CSRF-Token"] = http.cookies["ia_csrf"]
            (
                await http.post(
                    "/api/monitor/settings",
                    json=dict(
                        monitoring=True, discovery=False, symbols=["NVDA"], sources=False, scans=False, reports=False
                    ),
                )
            ).raise_for_status()
            clients.append(http)
            streams.append(await open_chat(http))

        async def send(ws, message):
            start = time.perf_counter()
            await ws.send(json.dumps(dict(message=message)))
            first = json.loads(await ws.recv())
            waits.append(1000 * (time.perf_counter() - start))
            if first["type"] == "error":
                assert first.get("retry_after")
                return "busy"
            assert first["type"] == "queued"
            received = []
            while True:
                event = json.loads(await ws.recv())
                assert event["type"] != "error", event.get("message")
                if event["type"] == "done":
                    assert "final_answer" in received or "local_action" in received
                    return "done"
                received.append(event["type"])

        async def inspect(i):
            client = clients[i]
            (
                await client.post(
                    "/api/monitor/import",
                    json=dict(headline="NVIDIA raises guidance " + users[i], issuer="NVIDIA", source="Fixture"),
                )
            ).raise_for_status()
            for _ in range(4):
                start = time.perf_counter()
                response = await client.post("/api/safety/kill-switch")
                halts.append(1000 * (time.perf_counter() - start))
                assert response.raise_for_status().json()["halted"]
                await asyncio.sleep(0.05)
            async with asyncio.timeout(12):
                while True:
                    response = (await client.get("/api/monitor/feed")).raise_for_status()
                    if response.json() and response.json()[0]["ready_at"]:
                        break
                    await asyncio.sleep(0.1)
            assert len(response.json()) == 1 and response.json()[0]["headline"].endswith(users[i])
            async with asyncio.timeout(5):
                while True:
                    newer = await client.get("/api/monitor/feed", headers={"If-None-Match": response.headers["etag"]})
                    if newer.status_code == 304:
                        assert not newer.content
                        break
                    response = newer.raise_for_status()

        start = time.process_time()
        wall = time.perf_counter()
        async with asyncio.timeout(90):
            five = await asyncio.gather(
                *(send(ws, "Generate my report from 2026-09-01 to 2026-09-07.") for ws in streams[:5]),
                *(inspect(i) for i in range(5)),
            )
            assert five[:5] == ["done"] * 5
            ids = set()
            for client in clients[:5]:
                reports = (await client.get("/api/reports")).raise_for_status().json()
                assert len(reports) == 1 and reports[0]["pdf_available"]
                ids.add(reports[0]["id"])
            assert len(ids) == 5
            ten = await asyncio.gather(*(send(ws, "Show my portfolio.") for ws in streams))
            assert ten.count("done") >= 5
            await streams[0].send(json.dumps(dict(message="Show my portfolio.")))
            assert json.loads(await streams[0].recv())["type"] == "queued"
            await streams[0].close()
            replacement = await open_chat(clients[0])
            async with asyncio.timeout(10):
                while await send(replacement, "show my exposure") != "done":
                    await asyncio.sleep(1)
        return dict(
            tier="loopback fixture, PostgreSQL, deterministic inference",
            five_reports=len(ids),
            ten_completed=ten.count("done"),
            ten_busy=ten.count("busy"),
            ack_p95_ms=percentile(waits),
            ack_max_ms=max(waits),
            halt_p95_ms=percentile(halts),
            halts=len(halts),
            disconnect_recovered=True,
            cpu_seconds=time.process_time() - start,
            elapsed=time.perf_counter() - wall,
            rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
        )


async def run():
    from scripts.soak_acceptance import verify_database

    await verify_database(os.environ["TEST_DATABASE_URL"], os.environ["TEST_DATABASE_DISPOSABLE_TOKEN"])
    from tests.e2e import fixture_server as server

    logging.getLogger("apscheduler").setLevel(logging.ERROR)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(sock.getsockname()[1])
        app = uvicorn.Server(uvicorn.Config(server.app, log_level="error", access_log=False))
        # The fixture creates the disposable users during startup.
        task = asyncio.create_task(app.serve(sockets=[sock]))
        try:
            result = await measure(url, app)
        finally:
            app.should_exit = True
            await task
    print(json.dumps(result, indent=2))
    Path(".qa/household.json").write_text(json.dumps(result, indent=2))
    assert result["ack_max_ms"] <= 1000 and result["halt_p95_ms"] <= 250


if __name__ == "__main__":
    asyncio.run(run())

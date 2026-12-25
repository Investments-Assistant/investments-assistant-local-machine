"""Authenticated, bounded chat transport. Pending work belongs to one owner and connection."""

import re
import json
import time
import asyncio
from contextlib import suppress
from collections import deque

from fastapi import APIRouter, WebSocket, HTTPException, WebSocketDisconnect

from src.config import settings
from src.web.auth import SESSION_COOKIE, websocket_principal, websocket_origin_allowed
from src.web.chat_actions import command
from src.agent.utils.logger import get_logger

router = APIRouter()
logger = get_logger(__name__)


class HouseholdQueue:
    """One FIFO place per account, two chat turns in progress, all model access still serial."""

    def __init__(self):
        self.admitted = {}
        self.recent = {}
        self.slots = asyncio.Semaphore(2)

    def retry_after(self, key):
        now = time.monotonic()
        # Drop inactive keys to avoid retaining an unbounded history of users.
        self.recent = {k: v for k, v in self.recent.items() if v[-1] > now - 60}
        stamps = self.recent.setdefault(key, deque())
        while stamps and stamps[0] <= now - 60:
            stamps.popleft()
        if len(stamps) >= 12:
            return int(stamps[0] + 60 - now) + 1
        stamps.append(now)
        if key in self.admitted or len(self.admitted) >= 8:
            return 5
        return 0

    def stats(self):
        return {
            "admitted": len(self.admitted),
            "oldest_seconds": round(time.monotonic() - min(self.admitted.values()), 1) if self.admitted else 0,
        }


queue = HouseholdQueue()


def parse_message(raw):
    if len(raw.encode("utf-8")) > 131072:
        raise ValueError
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        message = raw
    else:
        message = data.get("message") if isinstance(data, dict) else None
    if not isinstance(message, str) or not message.strip() or len(message) > settings.max_chat_message_chars:
        raise ValueError
    return message.strip()


async def _respond(ws, session, user_id, message):
    from src.web.auth import validate_principal
    from src.security.sessions import cookie_authority

    key = user_id or "development"
    if delay := queue.retry_after(key):
        await ws.send_json({"type": "error", "message": f"Chat busy. Retry in {delay} seconds.", "retry_after": delay})
        return
    queue.admitted[key] = time.monotonic()
    try:
        await ws.send_json({"type": "queued", "position": len(queue.admitted)})
        cookie = ws.cookies.get(SESSION_COOKIE)
        with cookie_authority(cookie):
            if action := await command(user_id, message):
                await ws.send_json(action)
                await ws.send_json({"type": "done"})
                return
            async with asyncio.timeout(180), queue.slots:
                current = websocket_principal(ws)
                if not current or current.user_id != user_id:
                    raise HTTPException(401)
                if user_id:
                    await validate_principal(current, cookie)
                async for event in session.chat(message):
                    await ws.send_json(event)
    except (TimeoutError, RuntimeError, ValueError):
        await ws.send_json({"type": "error", "message": "Local service busy or unavailable. Retry in 5 seconds."})
    finally:
        queue.admitted.pop(key, None)


async def _listen(websocket, session, principal):
    from src.web.auth import validate_principal

    receiving = asyncio.create_task(websocket.receive_text())
    running = None
    try:
        while True:
            if running:
                done, _ = await asyncio.wait((receiving, running), return_when=asyncio.FIRST_COMPLETED)
                if running in done:
                    await running
                    running = None
            raw = await receiving
            if running:
                await websocket.close(code=1013, reason="One request at a time. Retry in 5 seconds.")
                return
            current = websocket_principal(websocket)
            if not current or current.user_id != principal.user_id:
                raise HTTPException(401)
            if current.user_id:
                await validate_principal(current, websocket.cookies.get(SESSION_COOKIE))
            try:
                message = parse_message(raw)
            except ValueError:
                await websocket.close(code=1009, reason="Invalid or oversized message")
                return
            # Keep reading during inference so a disconnect releases the account and cancels queued work.
            receiving = asyncio.create_task(websocket.receive_text())
            running = asyncio.create_task(_respond(websocket, session, principal.user_id, message))
    finally:
        tasks = [t for t in (receiving, running) if t]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@router.websocket("/ws/chat/{session_id}")
async def websocket_chat(websocket: WebSocket, session_id: str) -> None:
    """WebSocket endpoint for real-time streaming chat with the agent."""
    # IP check for WebSocket
    from src.web.routes import _get_client_ip

    ip = _get_client_ip(websocket)
    if not settings.is_development and not settings.is_ip_allowed(ip):
        logger.warning("WS blocked from %s", ip)
        await websocket.close(code=4003, reason="Access denied")
        return
    if not websocket_origin_allowed(websocket):
        await websocket.close(code=4003, reason="Origin not allowed")
        return
    principal = websocket_principal(websocket)
    if principal is None:
        await websocket.close(code=4001, reason="Authentication required")
        return
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", session_id):
        await websocket.close(code=4400, reason="Invalid session")
        return
    from src.web.auth import validate_principal

    if principal.user_id:
        try:
            await validate_principal(principal, websocket.cookies.get(SESSION_COOKIE))
        except HTTPException:
            await websocket.close(code=4001, reason="Authentication required")
            return

    await websocket.accept()
    logger.info("Authenticated WebSocket connected")

    from src.agent.orchestrator import get_or_create_session

    session = get_or_create_session(session_id, principal.user_id)
    await session.load_history_from_db()

    parent = asyncio.current_task()
    authority_lost = False

    async def watch_authority():
        nonlocal authority_lost
        while True:
            await asyncio.sleep(1)
            current = websocket_principal(websocket)
            try:
                if current is None:
                    raise HTTPException(401, "Session expired")
                if current.user_id:
                    await validate_principal(current, websocket.cookies.get(SESSION_COOKIE))
            except HTTPException:
                authority_lost = True
                parent.cancel()
                return

    watcher = asyncio.create_task(watch_authority())
    try:
        await _listen(websocket, session, principal)
    except HTTPException:
        await websocket.close(code=4001, reason="Session expired")
    except asyncio.CancelledError:
        if not authority_lost:
            raise
        await websocket.close(code=4001, reason="Session no longer active")
    except WebSocketDisconnect:
        logger.info("WebSocket disconnected")
    except Exception as exc:
        logger.warning("WebSocket error (%s)", type(exc).__name__)
        with suppress(Exception):
            await websocket.send_json({"type": "error", "message": "Chat transport unavailable"})
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)

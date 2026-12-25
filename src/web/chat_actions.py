"""Exact user commands, only at the authenticated chat boundary. No model or order callbacks."""

import re
from datetime import UTC, datetime, timedelta

from src.db.models import User
from src.db.database import async_session
from src.web.monitor import feed
from src.web.authority import status
from src.news.collection import poll_due, source_status
from src.research.shadow import compare, owner_inputs, practice_limits
from src.operations.workloads import simulation_work


def reply(text, control=None):
    return {"type": "local_action", "text": text, "control": control}


async def _scan(user_id):
    async with async_session() as session:
        user = await session.get(User, user_id)
        symbols = user.preferences.get("event_watchlist", [])
        if not symbols:
            return reply("Choose watchlist symbols in Alerts first.", "monitor")
        sources = await source_status(session, user_id, symbols=symbols)
    # Reuse the same provider leases. A manual scan cannot reset a cooldown or someone else's quotes.
    if sources["enabled"]:
        await poll_due(requested_by=user_id, symbols=symbols)
    async with async_session() as session:
        rows = await feed(session, user_id)
    lines = ["Recent local alerts. Newly retrieved articles are processed in the background."]
    for symbol in symbols:
        latest = next((row for row in rows if row["symbol"] == symbol), None)
        lines.append(symbol + " · " + (latest["headline"] if latest else "No recent alert"))
    return reply("\n".join(lines), "monitor")


async def _explain(user_id, revision):
    async with async_session() as session:
        rows = await feed(session, user_id)
    if revision:
        rows = [r for r in rows if r["revision_id"] == revision]
    if len(rows) != 1:
        return reply("Select Explain on a current alert so I can identify the exact revision.", "monitor")
    row = rows[0]
    assessment = row["assessment"] or {}
    fields = [
        row["headline"],
        row["source"],
        row["verification"],
        assessment.get("inference") or assessment.get("reason") or "Assessment pending",
        assessment.get("contrary"),
        assessment.get("invalidation"),
        row.get("decision"),
        "Revision " + row["revision_id"],
    ]
    return reply("\n".join(filter(None, fields)), "monitor")


async def _simulate(user_id, symbol):
    if not symbol:
        return reply("Which symbol? For example, “simulate this idea NVDA” replays the last day of local observations.")
    now = datetime.now(UTC)
    async with async_session() as session:
        inputs = await owner_inputs(session, user_id, symbol, now - timedelta(days=1), now)
    result = await simulation_work.arun(compare, limits=practice_limits(symbol, now), timeout=10, **inputs)
    lines = [f"Hypothetical {symbol} · last 24 hours · {result['usable']} usable observations. No order placed."]
    for name, row in result["results"].items():
        lines.append(f"{name} · {row['fills']} fills · {row['net_return']}% net · {row['costs']} USD costs")
    if result["failures"]:
        lines.append("Data gaps · " + str(result["failures"]))
    lines.append("Assumptions · " + str(result["assumptions"]))
    return reply("\n".join(lines))


async def command(user_id, message):
    if not user_id:
        return None
    phrase = " ".join(message.strip(" .?!").lower().split())
    if phrase == "halt my automation":
        return reply(
            "Use the authenticated halt button to stop new automated orders today. "
            "Existing orders still need review and cancellation.",
            "halt",
        )
    if phrase == "scan my watchlist now":
        return await _scan(user_id)
    if match := re.fullmatch(r"explain this alert(?: ([a-z0-9-]{1,36}))?", phrase):
        return await _explain(user_id, match[1])
    if match := re.fullmatch(r"simulate this idea(?: ([a-z][a-z0-9.]{0,9}))?", phrase):
        return await _simulate(user_id, (match[1] or "").upper())
    if phrase not in ("show my exposure", "show pending orders"):
        return None
    async with async_session.begin() as session:
        state = await status(session, user_id)
    if phrase == "show pending orders":
        orders = [
            " · ".join(str(row.get(key, "")) for key in ("symbol", "side", "quantity", "status", "id"))
            for row in state["pending_orders"]
        ]
        return reply("\n".join(orders) or "No pending event orders.", "monitor")
    lines = [f"Event allocation · {state['environment'] or 'no mandate'} · cash {state['cash']} USD"]
    lines.extend(f"{symbol} · {qty} shares" for symbol, qty in state["positions"].items())
    for item in state["unresolved_holdings"]:
        lines.append(f"Earlier {item['environment']} mandate · {item['positions']}")
    return reply("\n".join(lines), "monitor")

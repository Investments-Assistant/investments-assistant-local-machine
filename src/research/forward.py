"""Append-only, single-symbol XNYS campaign. Only aggregates and hashes survive the day."""

import os
import json
from decimal import Decimal
import hashlib
from pathlib import Path
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from collections import Counter

from src.events.resolve import ROLES, REGISTRY
from src.research.shadow import BRANCHES, ASSUMPTIONS, compare, practice_limits
from src.execution.policy import digest
from src.research.event_replay import timestamp
from src.execution.event_strategy import VERSION

SESSIONS = 60
REVIEWS = (20, 40)
MAX_BYTES = 256 * 1024


@lru_cache(maxsize=1)
def code_hash():
    root = Path(__file__).resolve().parents[1]
    files = (
        "events/assessment.py",
        "events/resolve.py",
        "events/evidence.py",
        "events/pipeline.py",
        "execution/event_strategy.py",
        "research/forward.py",
        "research/shadow.py",
        "research/event_replay.py",
    )
    return digest([REGISTRY, ROLES, [(name, hashlib.sha256((root / name).read_bytes()).hexdigest()) for name in files]])


@lru_cache(maxsize=8)
def schedule(start):
    import exchange_calendars as calendars

    cal = calendars.get_calendar("XNYS")
    dates = cal.sessions_in_range(start.date(), start.date() + timedelta(days=120))
    return [
        (date.date().isoformat(), cal.session_close(date).to_pydatetime())
        for date in dates
        if cal.session_open(date) > start
    ][:SESSIONS]


def profile(*, owner, symbol, minimum_eligible, min_quotes, model_hash, policies, observed=False):
    if not owner or minimum_eligible < 1 or not 3 <= min_quotes <= 5000 or not policies:
        raise ValueError("Explicit owner, source rules and minimum samples required")
    limits = practice_limits(symbol, datetime.now(UTC))
    return dict(
        origin="same_day_local" if observed else "fixture",
        owner_hash=digest(owner),
        symbol=symbol,
        calendar="XNYS",
        strategy=VERSION,
        code=code_hash(),
        model=model_hash,
        policies=sorted(policies),
        minimum_eligible=minimum_eligible,
        min_quotes=min_quotes,
        assumptions=ASSUMPTIONS,
        limits=limits.model_dump(mode="json", exclude={"expires_at"}),
    )


def _append(path, previous, entries):
    """Compare the complete previous log under the writer lock. Never truncate or repair in place."""
    import fcntl

    with open(path, "a+b", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW, 0o600)) as file:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        file.seek(0)
        if file.read(MAX_BYTES + 1) != previous:
            raise ValueError("Campaign changed during capture")
        chain = hashlib.sha256(previous)
        for entry in entries:
            line = (
                json.dumps(
                    dict(entry, previous=chain.hexdigest(), checksum=digest(entry)),
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
                + b"\n"
            )
            if file.tell() + len(line) > MAX_BYTES:
                raise ValueError("Campaign log capacity")
            file.write(line)
            chain.update(line)
        file.flush()
        os.fsync(file.fileno())


def start(path, plan, *, now):
    if Path(path).exists() or len(schedule(now)) != SESSIONS:
        raise ValueError("A fresh path and exchange calendar required")
    _append(path, b"", [dict(kind="start", at=now.isoformat(), plan=plan)])


def read(path, *, now):
    with Path(path).open("rb") as file:
        raw = file.read(MAX_BYTES + 1)
    if not raw.endswith(b"\n") or len(raw) > MAX_BYTES:
        raise ValueError("Incomplete campaign log")
    previous = hashlib.sha256()
    days, reviews = [], []
    last = None
    for line in raw.splitlines(keepends=True):
        item = json.loads(line)
        at = timestamp(item["at"])
        prefix, checksum = item.pop("previous"), item.pop("checksum")
        if prefix != previous.hexdigest() or checksum != digest(item) or at > now or (last and at < last):
            raise ValueError("Campaign integrity or clock failure")
        previous.update(line)
        if last is None:
            if item["kind"] != "start":
                raise ValueError("Missing campaign registration")
            plan = item["plan"]
            calendar = schedule(at)
        elif len(days) in REVIEWS and len(days) not in reviews:
            if item["kind"] != "review" or item["after"] != len(days):
                raise ValueError("Data quality review required")
            reviews.append(len(days))
        else:
            if len(days) >= SESSIONS:
                raise ValueError("Campaign complete")
            date, close = calendar[len(days)]
            if item["session"] != date or close > at or item["kind"] not in ("gap", "observation"):
                raise ValueError("Invalid exchange session")
            if item["kind"] == "observation" and at.date() != close.date():
                raise ValueError("No historical backfill")
            days.append(item)
        last = at
    return dict(raw=raw, plan=plan, calendar=calendar, days=days, reviews=reviews, sha256=previous.hexdigest())


def review(path, *, now):
    state = read(path, now=now)
    after = len(state["days"])
    if after not in REVIEWS or after in state["reviews"]:
        raise ValueError("Review only at session 20 or 40")
    _append(path, state["raw"], [dict(kind="review", at=now.isoformat(), after=after)])


def record(path, plan, inputs, *, now):
    """One same-day projection. A retry cannot replace a loss or fill a missing day."""
    state = read(path, now=now)
    if state["plan"] != plan or inputs["symbol"] != plan["symbol"]:
        raise ValueError("Frozen plan mismatch")
    days = state["days"]
    entries = []
    carry = next((day["carry"] for day in reversed(days) if day["kind"] == "observation"), None)
    for index in range(len(days), SESSIONS):
        if index in REVIEWS and index not in state["reviews"]:
            if entries:
                break
            raise ValueError("Data quality review required")
        day, close = state["calendar"][index]
        if close > now:
            break
        entry = dict(at=now.isoformat(), session=day)
        if day != now.date().isoformat():
            entries.append(dict(entry, kind="gap"))
            continue
        if any(
            timestamp(item["received_at"]).date() != now.date() or timestamp(item["received_at"]) > now
            for item in inputs["quotes"] + inputs["revisions"]
        ):
            raise ValueError("Same-day observations required")
        if any(
            item.get("policy") not in plan["policies"] or item.get("manual") is not False
            for item in inputs["revisions"]
        ):
            raise ValueError("Source rules changed")
        if plan["origin"] == "same_day_local" and any(
            row.get("manual") is not False or row.get("entitled") is not True for row in inputs["quotes"]
        ):
            raise ValueError("External observation provenance required")
        result = compare(**inputs, limits=practice_limits(plan["symbol"], now), carry=carry)
        projection = {
            key: result[key]
            for key in ("input_sha256", "carry", "observations", "usable", "events", "results", "failures")
        }
        projection["iex_only"] = all(q.get("venue") == "IEX" for q in inputs["quotes"])
        entries.append(dict(entry, kind="observation", **projection))
    if entries:
        _append(path, state["raw"], entries)
    return len(entries)


def report(state):
    plan = state["plan"]
    rows = [day for day in state["days"] if day["kind"] == "observation"]
    covered = sum(day["usable"] >= plan["min_quotes"] and not day["iex_only"] for day in rows)
    failures = Counter()
    for day in rows:
        failures.update(day["failures"])
    totals = {}
    for branch in BRANCHES:
        paths = [row["results"][branch] for row in rows]
        totals[branch] = dict(
            net_return=paths[-1]["net_return"] if paths else "0",
            drawdown=str(max((Decimal(p["drawdown"]) for p in paths), default=Decimal(0))),
            costs=str(sum(Decimal(p["costs"]) for p in paths)),
            **{
                metric: sum(p[metric] for p in paths)
                for metric in ("eligible", "fills", "closed_trades", "abstentions", "unfilled")
            },
        )
    local = totals["local"]
    complete = (
        covered == SESSIONS
        and state["reviews"] == list(REVIEWS)
        and plan["origin"] == "same_day_local"
        and plan["strategy"] == VERSION
        and plan["code"] == code_hash()
        and plan["minimum_eligible"] >= 1
        and local["eligible"] >= plan["minimum_eligible"]
        and local["closed_trades"] > 0
        and totals["buy_and_hold"]["fills"] > 0
        and not rows[-1]["carry"]["local"]["halted"]
    )
    return dict(
        verdict="REVIEW ONLY" if complete else "INSUFFICIENT EVIDENCE",
        scheduled=len(state["days"]),
        covered=covered,
        reviews=state["reviews"],
        gaps=[day["session"] for day in state["days"] if day["kind"] == "gap"],
        observations=sum(row["observations"] for row in rows),
        usable=sum(row["usable"] for row in rows),
        events=sum(row["events"] for row in rows),
        failures=dict(failures),
        results=totals,
        forward=dict(
            version=plan["strategy"],
            sessions=covered if plan["origin"] == "same_day_local" else 0,
            evidence_sha256=state["sha256"],
            net_return=local["net_return"],
            costs=str(round(Decimal(local["costs"]), 4)),
            drawdown=str(round(Decimal(local["drawdown"]), 4)),
        ),
    )

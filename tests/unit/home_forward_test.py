"""Fixture elapsed time is never credited to the operator's forward observations."""

from datetime import UTC, datetime, timedelta

import pytest

from src.research import forward
from src.execution.policy import PolicyDenied, digest
from tests.unit.event_broker_test import grant_values
from tests.unit.event_replay_test import revision
from src.execution.event_authority import Grant, forward_summary, require_forward_acceptance
from tests.unit.event_strategy_test import spec, quote

START = datetime(2026, 1, 1, tzinfo=UTC)
RULE = "b" * 64


def plan(**changes):
    return forward.profile(
        **(
            dict(owner="fixture", symbol="NVDA", minimum_eligible=2, min_quotes=3, model_hash="f" * 64, policies=[RULE])
            | changes
        )
    )


def observations(close, *, sell=False, with_news=True):
    at = close - timedelta(hours=1)
    item = revision(
        at,
        revision_id=at.isoformat(),
        policy=RULE,
        manual=False,
        headline="NVIDIA cuts guidance" if sell else "NVIDIA raises guidance",
        outcome="candidate exit" if sell else "candidate buy",
    )
    market = quote(at, size_unit="shares", manual=False, entitled=True)
    prices = dict(bid="99.97", ask="100.02") if sell else dict(bid="99.93", ask="99.98")
    return dict(
        symbol="NVDA",
        model="frozen",
        revisions=[item] if with_news else [],
        quotes=[
            quote(at - timedelta(seconds=2), size_unit="shares", manual=False, entitled=True),
            market,
            quote(at + timedelta(seconds=2), size_unit="shares", manual=False, entitled=True, **prices),
        ],
    )


def test_log_resume_projection_gap_and_tamper(tmp_path):
    path = tmp_path / "forward.jsonl"
    profile = plan()
    forward.start(path, profile, now=START)
    with pytest.raises(ValueError, match="fresh path"):
        forward.start(path, profile, now=START)
    days = forward.schedule(START)
    first, third = days[0][1], days[2][1]
    packet = observations(first)
    with pytest.raises(ValueError, match="Frozen plan"):
        forward.record(path, plan(symbol="MSFT"), packet, now=first)
    with pytest.raises(ValueError, match="Source rules"):
        forward.record(path, profile, observations(first) | dict(revisions=[revision(first, manual=True)]), now=first)
    assert forward.record(path, profile, packet, now=first) == 1
    initial = path.read_bytes()
    assert b"NVIDIA" not in initial and b"raises" not in initial and b"bid_size" not in initial
    assert forward.record(path, profile, packet, now=first) == 0 and path.read_bytes() == initial
    assert forward.read(path, now=first)["days"][0]["carry"]["local"]["shares"] == "2"
    assert forward.record(path, profile, observations(third, sell=True), now=third) == 2
    assert path.read_bytes().startswith(initial)
    state = forward.read(path, now=third)
    summary = forward.report(state)
    assert summary["gaps"] == [days[1][0]]
    assert summary["results"]["local"]["closed_trades"] == 1
    assert summary["results"]["buy_and_hold"]["fills"] == 1
    assert summary["forward"]["sessions"] == 0
    assert summary["scheduled"] == 3 and summary["covered"] == 2
    with pytest.raises(ValueError, match="Review only"):
        forward.review(path, now=third)
    with pytest.raises(ValueError, match="clock failure"):
        forward.read(path, now=first)
    path.write_bytes(path.read_bytes().replace(b"NVDA", b"MSFT"))
    with pytest.raises(ValueError, match="integrity"):
        forward.read(path, now=third)
    path.write_bytes(initial[:-1])
    with pytest.raises(ValueError, match="Incomplete"):
        forward.read(path, now=third)


def test_sixty_simulated_sessions_never_authorize_review(tmp_path, monkeypatch):
    from src import config

    grant_path = tmp_path / "operator.json"
    monkeypatch.setattr(config.settings, "event_broker_grants_file", str(grant_path))
    path = tmp_path / "operator.json.forward.jsonl"
    profile = plan()
    forward.start(path, profile, now=START)
    for count, (_, close) in enumerate(forward.schedule(START), 1):
        inputs = observations(close, sell=count == 2, with_news=count <= 2)
        assert forward.record(path, profile, inputs, now=close) == 1
        if count in forward.REVIEWS:
            with pytest.raises(ValueError, match="quality review"):
                forward.record(path, profile, inputs, now=close)
            forward.review(path, now=close)
    summary = forward.report(forward.read(path, now=close))
    assert summary["reviews"] == [20, 40] and summary["covered"] == 60
    assert summary["results"]["local"]["eligible"] == 2
    assert summary["verdict"] == "INSUFFICIENT EVIDENCE" and summary["forward"]["sessions"] == 0
    # Even manually misreporting fixture days as observed cannot satisfy the server-side gate.
    grant = Grant(**grant_values(forward=dict(summary["forward"], sessions=60)))
    report = forward_summary(grant)
    assert report["status"] == "insufficient"
    with pytest.raises(PolicyDenied, match="FORWARD_ACCEPTANCE"):
        require_forward_acceptance(grant, spec(accept_forward=True, forward_hash=digest(report)))


def test_iex_and_manual_observations_cannot_qualify(tmp_path):
    path = tmp_path / "example.jsonl"
    profile = plan(observed=True)
    forward.start(path, profile, now=START)
    close = forward.schedule(START)[0][1]
    inputs = observations(close)
    inputs["quotes"][0]["manual"] = True
    with pytest.raises(ValueError, match="provenance"):
        forward.record(path, profile, inputs, now=close)
    for row in inputs["quotes"]:
        row.update(venue="IEX", manual=False, halted=None, size_unit="round_lots")
    forward.record(path, profile, inputs, now=close)
    report = forward.report(forward.read(path, now=close))
    assert report["forward"]["sessions"] == 0
    assert report["failures"]["UNKNOWN_HALT"] == 3 and report["failures"]["UNKNOWN_LIQUIDITY"] == 3
    assert not report["results"]["local"]["fills"] and report["results"]["local"]["abstentions"] == 1

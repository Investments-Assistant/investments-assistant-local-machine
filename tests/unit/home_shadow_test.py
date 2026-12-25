"""Synthetic timestamps and observations only. Nothing here counts as a forward session."""

from datetime import timedelta

import pytest

from src.research.shadow import compare
from tests.unit.event_replay_test import revision
from tests.unit.event_strategy_test import NOW, spec, quote


def market(seconds, **changes):
    return quote(NOW + timedelta(seconds=seconds), size_unit="shares") | changes


def run(quotes, **news):
    return compare(
        symbol="NVDA",
        limits=spec(),
        model="frozen",
        quotes=quotes,
        revisions=[revision(**news)],
    )


def test_comparison_requires_pre_event_and_later_executable_observation():
    evidence = [market(-5), market(0), market(1, bid="99.93", ask="99.98")]
    result = run(evidence)
    assert result["hypothetical"] and result["sessions"] == 1 and not result["failures"]
    assert result["results"]["cash"]["fills"] == 0
    for branch in ("rules", "local", "buy_and_hold"):
        path = result["results"][branch]
        assert path["fills"] == 1 and path["costs"] == "0.07"
    assert run(evidence[:-1])["results"]["local"]["fills"] == 0
    assert run(evidence[1:])["failures"]["MISSING_PRE_EVENT_REFERENCE"] == 1
    assert run(evidence[1:])["results"]["local"]["fills"] == 0
    unavailable = run(evidence, model="other")
    assert unavailable["results"]["rules"]["fills"] == 1
    assert unavailable["results"]["local"]["abstentions"] == 1
    assert unavailable["failures"]["MODEL_UNAVAILABLE"] == 1
    timeout = run(evidence, outcome="abstain", failure="MODEL_TIMEOUT")
    assert timeout["failures"]["MODEL_TIMEOUT"] == 1 and not timeout["results"]["local"]["fills"]
    duplicate = run([*evidence, evidence[-1]])
    assert duplicate["usable"] == 3 and duplicate["failures"]["DUPLICATE_OR_OLDER_QUOTE"] == 1


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"halted": None}, "UNKNOWN_HALT"),
        ({"size_unit": "round_lots"}, "UNKNOWN_LIQUIDITY"),
        ({"size_unit": None}, "UNKNOWN_LIQUIDITY"),
        ({"ask_size": 0}, "UNKNOWN_LIQUIDITY"),
        ({"bid_size": -4}, "UNKNOWN_LIQUIDITY"),
        ({"delay_seconds": 10}, "DELAYED_OR_HALTED"),
    ],
)
def test_unknown_liquidity_or_halt_invalidates_pending(changes, reason):
    report = run([market(-3), market(0), market(1, **changes), market(2, bid="99.93", ask="99.98")])
    assert report["failures"][reason] == 1
    assert not report["results"]["local"]["fills"]


def test_model_ready_time_insufficient_delay_and_stream_changes():
    base = [market(-5), market(0)]
    later = market(1, bid="99.93", ask="99.98")
    for quotes in [base + [later | {"feed": "other"}], [market(-5, venue="A"), market(0), later]]:
        assert run(quotes)["results"]["local"]["fills"] == 0
    result = run(base + [later], ready_at=(NOW + timedelta(milliseconds=500)).isoformat())
    assert result["results"]["local"]["fills"] == 0
    assert result["results"]["rules"]["fills"] == 1

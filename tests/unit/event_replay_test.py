"""Point-in-time regression cases. All quotations and classifications are synthetic."""

import json
from decimal import Decimal
from pathlib import Path
from datetime import timedelta

import pytest

from scripts.replay_events import evaluate
from src.research.event_replay import replay_events
from tests.unit.event_strategy_test import NOW, spec, quote, evidence


def run(news, quotes, **kwargs):
    return replay_events(symbol="NVDA", model="frozen", limits=spec(), quotes=quotes, revisions=news, **kwargs)


def revision(now=NOW, **fields):
    return evidence(now, model="frozen", issuer="NVIDIA", ready_at=now.isoformat()) | fields


def test_nvidia_weekend_and_syndication():
    monday = NOW.replace(hour=13, minute=55)
    friday = monday - timedelta(days=3)
    sunday = monday - timedelta(days=1)
    first_trade = monday.replace(hour=14, minute=30)

    def report(key, headline, at, **kwargs):
        return revision(at, revision_id=key, headline=headline, outcome="watch", effective_date="2026-11-22", **kwargs)

    event = report(
        "issuer",
        "NVIDIA board reinstates Jensen Huang as president and CEO",
        monday,
        origin_id="issuer",
        received_at=(monday + timedelta(seconds=3)).isoformat(),
        ready_at=(first_trade + timedelta(seconds=1)).isoformat(),
    )
    copy = event | dict(
        revision_id="syndicated", source="copy", official=False, received_at=(monday + timedelta(seconds=4)).isoformat()
    )
    reports = [
        report("support", "Analyst supports return of former NVIDIA CEO", friday, official=False),
        report("advocacy", "Public official calls for NVIDIA to reinstate former CEO", sunday, official=False),
        event,
        copy,
    ]
    first = quote(first_trade, bid="109.99", ask="110")
    result = run(reports[::-1], [first])
    assert [item["verification"] for item in result["alerts"]] == ["advocacy", "advocacy", "confirmed"]
    assert result["alerts"][-1]["available_at"] == event["received_at"]
    assert result["alerts"][-1]["origin_count"] == 3
    assert result["decisions"][-1]["move_pct"] == 10
    assert result["decisions"][-1]["above_price_limit"]
    assert not result["orders"]
    # Independent qualified guidance at that price also fails the price gate.
    priced = run([revision(first_trade)], [first])
    assert priced["decisions"][0]["result"] == "MOVE_ALREADY_OBSERVED"


def test_competing_denial():
    first = revision(headline="Microsoft CEO return rumored", issuer="Microsoft", official=False, outcome="watch")
    second = revision(
        NOW + timedelta(seconds=5),
        issuer="Microsoft",
        headline="Microsoft denies CEO return",
        revision_id="denial",
        outcome="watch",
    )
    result = replay_events(
        symbol="MSFT", model="frozen", limits=spec(symbols=["MSFT"]), quotes=[], revisions=[first, second]
    )
    assert [item["verification"] for item in result["alerts"]] == ["reported", "denied"]
    assert not result["orders"]


def test_friday_fetched_monday_and_late_score():
    late = revision(published_at=(NOW - timedelta(days=3)).isoformat())
    result = run([late], [quote()])
    assert result["alerts"][0]["available_at"] == NOW.isoformat()
    assert result["decisions"][0]["result"] == "NEWS_EXPIRED"
    ready = NOW + timedelta(seconds=4)
    result = run([revision(ready_at=ready.isoformat())], [quote(), quote(ready, bid="109.99", ask="110")])
    assert result["decisions"][0]["result"] == "MOVE_ALREADY_OBSERVED" and not result["orders"]


@pytest.mark.parametrize(
    "changes",
    [
        {"halted": True},
        {"session": "closed"},
        {"currency": "EUR"},
        {"ask_size": 1},
        {"ask": "101", "bid": "100.99"},
        {"bid": "94"},
        {"fee": None},
        {"fee": "0.01"},
        {"observed_at": NOW.isoformat()},
    ],
)
def test_unfillable_after_decision(changes):
    result = run([revision()], [quote(), quote(NOW + timedelta(seconds=1), **changes)])
    assert result["metrics"]["unfilled"] == 1 and not result["fills"]


def test_correction_invalidates_earlier_assessment():
    delayed = revision(ready_at=(NOW + timedelta(seconds=5)).isoformat())
    correction = revision(
        NOW + timedelta(seconds=3), revision_id="correction", headline="Correction NVIDIA cuts guidance"
    )
    result = run([delayed, correction], [quote()])
    assert result["alerts"][1]["verification"] == "correction"
    assert result["decisions"][-1]["result"] == "SUPERSEDED_EVIDENCE" and not result["orders"]


def test_no_same_quote_fill_and_expiry():
    assert not run([revision()], [quote(), quote()])["fills"]
    assert not run([revision()], [quote(), quote(NOW + timedelta(minutes=1))])["fills"]
    assert not run([revision()], [quote(), quote(NOW + timedelta(seconds=1))], slippage_bps=Decimal(1))["fills"]
    result = run([revision()], [quote(), quote(NOW + timedelta(seconds=1), ask="99.99")])
    assert result["metrics"]["sample_size"] == 1 and result["metrics"]["costs"] > 0
    assert result["metrics"]["net_return_pct"] < 0


def test_valid_time_model_and_universe():
    with pytest.raises(ValueError, match="Assessment"):
        run([revision(ready_at=(NOW - timedelta(seconds=1)).isoformat())], [])
    with pytest.raises(ValueError, match="observation"):
        run([], [quote(received_at=(NOW - timedelta(seconds=1)).isoformat())])
    with pytest.raises(ValueError, match="Unique revision"):
        run([revision(), revision()], [])
    assert run([revision(model="unknown")], [quote()])["decisions"][0]["result"] == "MODEL_UNAVAILABLE"


def test_identical_holdout_inputs_and_costs():
    report = evaluate(json.loads(Path("docs/acceptance/event-fixture-plan.json").read_bytes()))
    assert report["verdict"] == "INSUFFICIENT EVIDENCE" and len(report["results"]) == 48
    for symbol in ("MSFT", "NVDA"):
        for regime in ("flat", "rally", "fall"):
            rows = [
                r
                for r in report["results"]
                if r["symbol"] == symbol and r["regime"] == regime and r["split"] == "holdout"
            ]
            assert len({r["input_sha256"] for r in rows}) == 1
            assert rows[0]["net_return_pct"] == 0 and rows[0]["costs"] == 0
            assert rows[3]["closed_trades"] == 3 and rows[3]["costs"] > 0


def test_weekend_quote_cannot_fill_when_labelled_regular():
    sunday = NOW - timedelta(days=1)
    result = run([revision(sunday)], [quote(sunday), quote(sunday + timedelta(seconds=1))])
    assert not result["orders"] and not result["fills"]

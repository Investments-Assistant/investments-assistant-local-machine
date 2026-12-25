import csv
import json
from pathlib import Path
from datetime import UTC, datetime

import pytest

from src.events.resolve import REGISTRY, resolve, classify, identities, load_registry
from src.execution.event_strategy import direction


def test_filing_bankruptcy_is_material_without_inferred_trade():
    title = "NVIDIA filed Form 8-K, Item 1.03 (bankruptcy or receivership)"
    result = classify(title, official=True, issuer="0001045810")
    assert result is not None
    assert result["kind"] == "bankruptcy"
    assert result["verification"] == "filing"
    assert direction(title) == ""


def test_mixed_guidance_cannot_be_a_trade_signal():
    mixed = "NVIDIA raises guidance but cuts margin forecast"
    assert direction(mixed) == ""
    assert direction(mixed, version="guidance-v1") == "candidate buy"
    now = datetime(2026, 12, 4, tzinfo=UTC)
    for tail in (
        "and lowers margin outlook",
        "assuming demand rises",
        "subject to approval",
        "for FY2025",
        "for FY24",
        "for Q12025",
        "for Q1'25",
        "pending regulatory clearance",
        "and slashes its earnings outlook",
    ):
        assert not direction(f"NVIDIA raises guidance {tail}", as_of=now)


def test_all_parsed_sec_items_and_priority():
    from src.news.sec import ITEMS
    from src.events.resolve import FILING_KINDS

    assert set(FILING_KINDS) == set(ITEMS)
    for item in ITEMS:
        title = f"NVIDIA filed Form 8-K, Item {item} ({ITEMS[item]})"
        assert classify(title, issuer="NVIDIA", official=True)["verification"] == "filing"
        assert classify(title.replace("8-K", "8-K/A"))["verification"] == "correction"
    mixed = classify("NVIDIA filed Form 8-K, Item 2.02, Item 5.02, Item 1.03")
    assert mixed["kind"] == "bankruptcy"


def test_registry_extends_the_defaults_and_rejects_reassignment(tmp_path, monkeypatch):
    import src.events.resolve as lookup

    path = tmp_path / "issuers.json"
    role = dict(name="Synthetic Name", start="2025-01-01", end="2025-12-31")
    entry = dict(
        cik="0000000001",
        symbol="FIX",
        issuer="Fixture Inc",
        aliases=["Fixture Corp"],
        exchange="NASDAQ",
        currency="USD",
        roles=[role],
    )
    path.write_text(json.dumps([entry]))
    registry, roles = load_registry(path)
    assert len(registry) == len(REGISTRY) + 1 and set(REGISTRY) <= set(registry)
    monkeypatch.setattr(lookup, "REGISTRY", registry)
    monkeypatch.setattr(lookup, "ROLES", roles)
    assert classify("Fixture Corp raises guidance")["symbol"] == "FIX"
    title = "CEO Synthetic Name retires"
    assert resolve(title, published=datetime(2025, 6, 2, tzinfo=UTC)) == entry["cik"]
    assert resolve(title, published=datetime(2026, 6, 2, tzinfo=UTC)) is None
    for change in (
        dict(symbol="NVDA"),
        dict(cik="0001045810"),
        dict(aliases=["Intel"]),
        dict(roles=[dict(role, end="2024-01-01")]),
    ):
        path.write_text(json.dumps([entry | change]))
        with pytest.raises(ValueError):
            load_registry(path)


def test_frozen_quality():
    with Path("tests/fixtures/material_holdout.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    tp = fp = fn = false_confirmations = 0
    misses = []
    for row in rows:
        wanted = row["symbol"] != "-"
        issuer = next((it.issuer for it in REGISTRY.values() if it.symbol == row["symbol"]), None)
        official = row["origin"] == "issuer"
        actual = classify(row["headline"], official=official, issuer=issuer if official else None)
        hit = actual and actual["symbol"] == row["symbol"] and actual["verification"] == row["status"]
        if actual and not hit:
            fp += 1
            false_confirmations += actual["verification"] == "confirmed"
        if wanted and not hit:
            misses.append(row["headline"])
            fn += 1
        if hit:
            tp += 1
    print(dict(tp=tp, fp=fp, fn=fn, false_confirmations=false_confirmations, misses=misses))
    assert tp + fn >= 20 and len(rows) - tp - fn >= 20
    assert tp / (tp + fp) >= 0.9 and tp / (tp + fn) >= 0.9 and false_confirmations == 0


def test_scoped_name_and_syndication():
    now = datetime(2024, 1, 2, tzinfo=UTC)
    assert resolve("CEO Jensen Huang resigns", published=now) == "0001045810"
    assert resolve("CEO Jensen Huang resigns", published=now.replace(year=2026)) is None
    assert classify("NVIDIA raises guidance", issuer="Microsoft", official=True) is None
    assert classify("NVIDIA filed Form 8-K, Item 5.02", issuer="NVIDIA", official=True)["verification"] == "filing"
    title = "NVIDIA raises guidance"
    result = classify(title)
    groups = [identities(result, dict(title=title, source=f"wire{i}"), now) for i in range(5)]
    assert len(set(groups)) == 1
    assert identities(classify(title, official=True, issuer="NVIDIA"), dict(title=title), now)[2] != groups[0][2]


def test_accessions_amendments_and_ambiguous_names():
    now = datetime(2026, 12, 4, tzinfo=UTC)
    assert classify("META announces earnings") is None
    assert classify("Military intel chief resigns as CEO") is None
    assert classify("NASDAQ: META announces earnings")["symbol"] == "META"
    assert classify("NVIDIA expects to raise guidance", official=True, issuer="NVIDIA")["verification"] == "reported"
    title = "NVIDIA filed Form 8-K, Item 2.02 (results of operations)"
    result = classify(title, issuer="NVIDIA", official=True)
    assert (result["kind"], result["verification"]) == ("earnings", "filing")
    assert classify(title.replace("8-K", "8-K/A"), issuer="NVIDIA", official=True)["verification"] == "correction"

    def record(number, date="2026-12-01"):
        return identities(
            result, dict(title=title, provenance={"filing": dict(accession=number, report_date=date)}), now
        )

    later_receipt = identities(
        result,
        dict(title=title, provenance={"filing": dict(accession="a", report_date="2026-12-01")}),
        now.replace(day=5),
    )
    assert record("a") == later_receipt
    assert record("a")[0] == record("b")[0]
    assert record("a")[1] != record("b")[1] and record("a")[2] != record("b")[2]
    assert record("a")[0] != record("a", "2026-12-02")[0]


def test_syndicated_long_body_is_one_origin_even_when_headline_changes():
    from src.news.syndication import fingerprint

    now = datetime(2026, 12, 24, tzinfo=UTC)
    text = "The board released its quarterly guidance and investors will receive more details at the annual meeting."
    basis = fingerprint({"summary": text})
    assert basis["method"] == "normalized_exact_text_v1"

    def identity(title):
        return identities(classify(title), {"title": title, "provenance": {"syndication": basis}}, now)

    assert identity("NVIDIA raises guidance") == identity("NVIDIA raises quarterly guidance")
    assert identity("NVIDIA raises guidance")[2] != identity("Correction to NVIDIA earnings")[2]

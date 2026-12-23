import csv
from pathlib import Path
from datetime import UTC, datetime

from src.events.resolve import REGISTRY, resolve, classify, identities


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

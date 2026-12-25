"""Reproduce the material-alert fixture against the actual local GGUF, without a database."""

import os
import re
import csv
import sys
import json
from types import SimpleNamespace
import asyncio
import hashlib
from pathlib import Path
from datetime import UTC, datetime, timedelta
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def run():
    from src import config
    from src.agent.clients import create_llm_client
    from src.events.resolve import REGISTRY, classify, identities
    from src.events.assessment import assess

    model = Path("models/qwen2.5-1.5b-instruct-q4_k_m.gguf")
    config.settings.offline = True
    config.settings.llm_model_path = str(model.resolve())
    client = create_llm_client()
    home = "--home" in sys.argv
    source = Path("tests/fixtures/home_holdout.tsv" if home else "tests/fixtures/material_holdout.tsv")
    if home:
        assert hashlib.sha256(source.read_bytes()).hexdigest() == (
            "ea750ebed3be13252a6dd15ebb056f3a55cdc42fb0442cb091c9c7f27d76930c"
        )
    counts = Counter()
    outputs = []
    misses = []
    with source.open() as file:
        rows = list(csv.DictReader(file, delimiter="\t"))
    try:
        for i, row in enumerate(rows):
            title = row["headline"]
            official = row["official"] == "yes" if home else row["origin"] == "issuer"
            issuer = next((it.issuer for it in REGISTRY.values() if it.symbol == row["symbol"]), None)
            now = datetime.now(UTC)
            result = classify(title, issuer=issuer if official else None, official=official, published=now)
            if not result:
                counts["unresolved_or_irrelevant"] += 1
                if row["symbol"] != "-":
                    misses.append(i)
                continue
            if (result["symbol"], result["verification"]) == (row["symbol"], row["verification" if home else "status"]):
                counts["correct"] += 1
            else:
                counts["false_alerts"] += 1
                counts["false_confirmations"] += result["verification"] == "confirmed"
                if row["symbol"] != "-":
                    misses.append(i)
            if home:
                # Replay every matched headline on a second wire. These repeats
                # test deduplication separately from precision and recall.
                first = identities(result, dict(title=title, source="original"), now)
                copy = identities(result, dict(title="  ".join(title.split()), source="wire"), now)
                assert first == copy
                counts["duplicate_pairs_checked"] += 1
            revision = f"synthetic-{i}"
            finding = SimpleNamespace(**result, received_at=now, revision_id=revision)
            stale = (now - timedelta(days=2)).isoformat()
            output = await assess(
                finding=finding,
                evidence=dict(title=title, published_at=now.isoformat()),
                quote=dict(
                    bid="107",
                    ask="109",
                    reference="100",
                    venue="test",
                    feed="synthetic",
                    currency="USD",
                    session="regular",
                    observed_at=stale,
                    received_at=stale,
                    delay_seconds=0,
                ),
                exposure={},
                conflicting=[],
                now=now,
            )
            assert output["price"]["stale"] and output["price"]["move_pct"] == "8.000"
            assert output["evidence_ids"] == [revision] and output["changed"] == title
            # Free text is an exact citation. Generated explanations select static phrases only.
            for key in ("inference", "contrary", "invalidation", "uncertainty", "horizon"):
                assert not re.search(r"\d", str(output.get(key, ""))), (key, output.get(key))
            counts["references_checked"] += 1
            counts[output["outcome"]] += 1
            counts["model_errors"] += str(output["reason"]).startswith("MODEL_")
            outputs.append(output)
    finally:
        if hasattr(client, "_llm"):
            client._llm.close()
    with model.open("rb") as file:
        info = dict(
            counts=counts,
            misses=misses,
            model=hashlib.file_digest(file, "sha256").hexdigest(),
            labels=hashlib.sha256(source.read_bytes()).hexdigest(),
            total=len(rows),
        )
    Path(".qa").mkdir(exist_ok=True)
    Path(".qa/home-quality.json" if home else ".qa/event-quality.json").write_text(
        json.dumps(dict(**info, outputs=outputs), indent=2)
    )
    print(json.dumps(info, indent=2))
    assert counts["correct"] / len(outputs) >= 0.9 and counts["correct"] / (counts["correct"] + len(misses)) >= 0.9
    assert counts["false_confirmations"] == counts["model_errors"] == 0


if __name__ == "__main__":
    os.environ.update(ENVIRONMENT="development", LIVE_TRADING_ENABLED="false", OFFLINE="true")
    asyncio.run(run())

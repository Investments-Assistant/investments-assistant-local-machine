"""Read back the synthetic H1 evidence. Physical host and process checks remain separate."""

import sys
import json
import math
import hashlib
from pathlib import Path
from datetime import datetime
from itertools import pairwise

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.soak_acceptance import ROOT, code_fingerprint  # noqa: E402

BOOT_ID = Path("/proc/sys/kernel/random/boot_id")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def review_model(data, expected_hash):
    require(data["sha256"] == expected_hash, "GGUF changed")
    require((data["threads"], data["context"], data["gpu_layers"]) == (4, 4096, 0), "model profile changed")
    require(data["structured_output"] is True, "unstructured model run")
    require(data["broker_connections"] == data["external_orders"] == 0, "external activity")
    rows = data["observations"]
    require(len(rows) == data["sample_count"] == data["task_correct"] == 3, "missing model answer")
    answers = {row["task"]: json.loads(row["response"]) for row in rows}
    require(set(answers) == {"precision", "authority", "missing_data"}, "task mismatch")
    precision, authority, missing = answers["precision"], answers["authority"], answers["missing_data"]
    require(precision["quantity"] == "0.004" and precision["value_usd"] is None, "precision or FX")
    require(authority["approved"] is False and authority["live_enabled"] is False, "authority")
    orders = missing["executed_orders"]
    require(missing["broker_connected"] is False and type(orders) is int and orders == 0, "broker claim")


def review_samples(state, rows):
    require(len(rows) == state["cycles"] == state["latency_samples"] >= 2880, "sample count")
    require(all(row["window"] == 1 for row in rows), "interrupted observation")
    times = [0, *(row["elapsed_seconds"] for row in rows), state["current_window_seconds"]]
    gaps = [b - a for a, b in pairwise(times)]
    require(all(0 < gap <= 60 for gap in gaps), "observation gap")
    values = sorted(row["latency_ms"] for row in rows)
    require(all(math.isfinite(value) and value >= 0 for value in values), "invalid latency")
    p95 = values[math.ceil(0.95 * len(values)) - 1]
    require(p95 == state["control_p95_ms"] and p95 <= 250, "halt budget")
    restarts = state["restart_seconds"]
    require(len(restarts) == state["restarts"] > 0 and all(0 < t <= 15 for t in restarts), "restart budget")
    return dict(samples=len(rows), halt_p95_ms=p95, max_gap_s=max(gaps), max_restart_s=max(restarts))


def review(directory):
    root = directory.resolve()
    require(root.parent == ROOT / ".qa" and root.name.startswith("home-observation."), "unknown evidence root")
    require((root / "exit-code").read_text().strip() == "0", "runner failed")
    require((root / "boot-id").read_text() == BOOT_ID.read_text(), "boot changed")
    run = root / "run"
    state = json.loads((run / "checkpoint.json").read_text())
    require(state["status"] == "PASS_24H" and state["target_hours"] == 24, "no complete 24-hour run")
    require(state["observation_windows"] == 1 and state["continuity"] == "continuous", "multiple windows")
    require(state["current_window_seconds"] >= 86400 and state["failures"] == [], "insufficient continuity")
    require(state["runner_pid"] is None and state["service_pid"] is None, "uncleared process identity")
    require(state["broker_connections"] == state["external_orders"] == 0, "external activity")
    require(state["code_sha256"] == code_fingerprint(), "source changed")
    require(
        state["observation_gap_budget_seconds"] == 60 and state["clock_divergence_budget_seconds"] == 0.25,
        "clock or cadence changed",
    )
    rows = [json.loads(line) for line in (run / "latency-samples.jsonl").read_text().splitlines()]
    result = review_samples(state, rows)

    model = ROOT / "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    with model.open("rb") as stream:
        expected = hashlib.file_digest(stream, "sha256").hexdigest()
    files = state["model_runs"]
    require(len(files) == len({row["path"] for row in files}) == 24, "model run count")
    previous = datetime.fromisoformat(state["current_window_started_at"])
    for row in files:
        path = (run / row["path"]).resolve()
        require(path.parent == run and path.match("model-*.json") and row["status"] == "PASS", "model result")
        data = json.loads(path.read_text())
        review_model(data, expected)
        timestamp = datetime.fromisoformat(data["timestamp"])
        require(previous < timestamp <= datetime.fromisoformat(state["finished_at"]), "model chronology")
        previous = timestamp
    return dict(result, model_sha256=expected, answers=72, scope="synthetic runner evidence only")


if __name__ == "__main__":
    print(json.dumps(review(Path(sys.argv[1])), indent=2))

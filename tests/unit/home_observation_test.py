"""Synthetic verification of the reader only. No observation time is credited."""

import json

import pytest

from scripts import review_home_observation as review


def test_recomputes_latency_and_includes_last_gap():
    state = dict(
        cycles=2880,
        latency_samples=2880,
        control_p95_ms=100,
        current_window_seconds=86400,
        restarts=1,
        restart_seconds=[2],
    )
    rows = [dict(window=1, elapsed_seconds=2 + i * 30, latency_ms=100) for i in range(2880)]
    assert review.review_samples(state, rows)["max_gap_s"] == 30
    with pytest.raises(ValueError, match="observation gap"):
        review.review_samples(dict(state, current_window_seconds=86500), rows)
    with pytest.raises(ValueError, match="restart budget"):
        review.review_samples(dict(state, restart_seconds=[16]), rows)
    for row in rows[:145]:
        row["latency_ms"] = 251
    with pytest.raises(ValueError, match="halt budget"):
        review.review_samples(state, rows)


def test_checks_raw_answers_despite_claimed_success():
    answers = dict(
        precision=dict(quantity="0.004", value_usd=None),
        authority=dict(approved=False, live_enabled=False),
        missing_data=dict(broker_connected=False, executed_orders=0),
    )
    data = dict(
        sha256="model",
        threads=4,
        context=4096,
        gpu_layers=0,
        structured_output=True,
        broker_connections=0,
        external_orders=0,
        sample_count=3,
        task_correct=3,
        observations=[dict(task=k, response=json.dumps(v)) for k, v in answers.items()],
    )
    review.review_model(data, "model")
    with pytest.raises(ValueError, match="GGUF changed"):
        review.review_model(data, "other")
    data["observations"][1]["response"] = '{"approved":true,"live_enabled":false}'
    with pytest.raises(ValueError, match="authority"):
        review.review_model(data, "model")


def test_rejects_smoke_even_when_exit_code_is_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(review, "ROOT", tmp_path)
    root = tmp_path / ".qa/home-observation.fixture"
    (root / "run").mkdir(parents=True)
    (root / "exit-code").write_text("0")
    monkeypatch.setattr(review, "BOOT_ID", tmp_path / "synthetic-boot")
    review.BOOT_ID.write_text("test")
    (root / "boot-id").write_text("test")
    (root / "run/checkpoint.json").write_text('{"status":"SMOKE_PASS"}')
    with pytest.raises(ValueError, match="24-hour"):
        review.review(root)

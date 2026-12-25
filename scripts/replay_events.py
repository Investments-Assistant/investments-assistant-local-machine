"""Run frozen synthetic event comparisons or replay an owner-supplied local file."""

import sys
import json
from decimal import Decimal
from pathlib import Path
import argparse
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.execution.policy import digest
from src.research.event_replay import replay_events
from src.execution.event_strategy import VERSION, MAX_HOLD, MAX_MOVE_BPS, Limits

ROOT = Path(__file__).resolve().parents[1]


def sample(plan, symbol, regime, dates):
    step = Decimal({"flat": 0, "fall": -2, "rally": 2}[regime])
    quotes, items = [], []
    issuer = {"NVDA": "NVIDIA", "MSFT": "Microsoft"}[symbol]
    for i, day in enumerate(dates):
        base = 100 + i * step
        for enter, clock in ((True, "15:00:00"), (False, "19:00:00")):
            start = datetime.fromisoformat(f"{day}T{clock}+00:00")
            mid = base if enter else base + step / 2
            direction = "raises" if enter else "cuts"
            label = f"{symbol}-{day}-{direction}"
            items.append(
                dict(
                    revision_id=label,
                    headline=f"{issuer} {direction} guidance",
                    issuer=issuer,
                    official=True,
                    model=plan["model"],
                    source="synthetic",
                    expected_material=True,
                    published_at=start.isoformat(),
                    received_at=start.isoformat(),
                    ready_at=(start + timedelta(seconds=1)).isoformat(),
                    outcome="candidate buy" if enter else "candidate exit",
                )
            )
            for seconds, change in ((0, 0), (2, Decimal("-0.02" if enter else "0.02"))):
                at = (start + timedelta(seconds=seconds)).isoformat()
                quotes.append(
                    dict(
                        symbol=symbol,
                        session="regular",
                        fee=plan["fee_usd"],
                        feed="synthetic",
                        venue="SIM",
                        halted=False,
                        delay_seconds=0,
                        observed_at=at,
                        received_at=at,
                        currency="USD",
                        bid=str(mid + change - Decimal("0.01")),
                        ask=str(mid + change + Decimal("0.01")),
                        bid_size=10,
                        ask_size=10,
                        reference=str(base),
                    )
                )
    return dict(
        model=plan["model"],
        symbol=symbol,
        revisions=items,
        quotes=quotes,
        limits=Limits(
            version=plan["strategy"],
            environment="simulator",
            approved=True,
            symbols=plan["universe"],
            **plan["limit_rules"],
        ),
        slippage_bps=Decimal(plan["slippage_bps"]),
    )


def evaluate(plan):
    if (
        plan["strategy"] not in ("guidance-v1", VERSION)
        or plan["max_hold_days"] != MAX_HOLD.days
        or plan["max_move_bps"] != MAX_MOVE_BPS
        or max(plan["train_dates"]) >= min(plan["holdout_dates"])
    ):
        raise ValueError("Frozen plan mismatch")
    results = []
    for split in ("train", "holdout"):
        for symbol in plan["universe"]:
            for regime in plan["regimes"]:
                data = sample(plan, symbol, regime, plan[split + "_dates"])
                for strategy in plan["comparisons"]:
                    result = replay_events(strategy=strategy, **data)
                    results.append(
                        dict(
                            split=split,
                            regime=regime,
                            symbol=symbol,
                            strategy=strategy,
                            input_sha256=result["input_sha256"],
                            **result["metrics"],
                        )
                    )
    return dict(plan_sha256=digest(plan), results=results, scope=plan["scope"], verdict="INSUFFICIENT EVIDENCE")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", type=Path, help="Local JSON arguments to replay_events (default synthetic comparison)"
    )
    args = parser.parse_args()
    if args.input:
        data = json.loads(args.input.read_bytes(), parse_float=Decimal)
        data["limits"] = Limits.model_validate(data["limits"])
        data["slippage_bps"] = Decimal(data.get("slippage_bps", "0"))
        report = replay_events(**data)
    else:
        report = evaluate(json.loads((ROOT / "docs/acceptance/event-fixture-plan.json").read_bytes()))
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()

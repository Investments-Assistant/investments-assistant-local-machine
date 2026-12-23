# Local event assistant · resumable checklist

Base `59ad14d`, Alembic `0020_broker_submission`. Branch `goal/local-event-assistant`. Read the full untracked owner plan `Investment_Assistant_Goal.md` before changes. No private database, real-money activation, account reads or orders. Preserve the earlier historical handoffs.

- [ ] M1 · Baseline, disposable checks, offline gates, staged isolation, restart and model
- [ ] M2 · Source rights, due polling, revision queue and quotes
- [ ] M3 · Registry, factual alerts, local assessment, quality and evidence
- [ ] M4 · Subscription, Discord outbox and 100-event timing
- [ ] M5 · Standing mandate, simulator, IBKR, fencing and browser proof
- [ ] M6 · Chronological replay, shadow results and operational recovery
- [ ] M7 · Consolidation, evidence index, capability copy, final tests and runbook

Working on M1–5. Last pass `poetry run ruff check --no-fix src/news src/execution` and 61 requested unit cases. Focused integration and full baseline in isolated git archive under `.qa/baseline/.qa/`. No starting failures yet. Browser plugin not available. Playwright flow under test goes from local login to monitoring setup, alert, Recommend, Auto simulator entry/exit and revocation. Held-out material labels frozen before implementation, with copy, headline and quote scenarios exercised separately. Next run the complete local check on the baseline and connect the event pipeline to the existing lease, alert and inference paths.

Operator evidence tracked separately for approved connected paper, real webhook, final-host 24 h, API entitlements and forward sample. Live activation remains outside this goal.

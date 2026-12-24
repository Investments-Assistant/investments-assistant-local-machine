# Local event assistant · resumable checklist

Branch `goal/local-event-assistant`, base `59ad14d`, Alembic 0020 → 0021. The full owner plan was read before changes. No private database, real account, live activation or added service spend.

- [x] M1 · Baseline 1,438 tests and 24 browser checks. No starting failures. Offline installation, WAN/DNS denial, cached chat, real model, restart and restore of 44 tables and sequences passed.
- [x] M2 · Source permissions, due polling, revision queue and quotes. Two public feeds, 30 captured revisions, matched offline replay. See [source grants](docs/SOURCES.md).
- [x] M3 · Original strict score 21/22. Corrected 22/22, all 22 negatives suppressed. Real GGUF checked 22 citations, 21 abstentions. See `.qa/event-quality.json`.
- [x] M4 · Scoped alerts and Discord mock. 100 visible headlines in 20 bursts, p95 display 1.104 s, attempt 0.803 s, assessment 19.128 s.
- [x] M5 · Standing mandate, simulator entry and exit, IBKR contract tests, browser preview, halt, costs, revocation and changed forward evidence. No external orders.
- [x] M6 · Chronological replay, shadow capture, model contention, 51-event backlog, disk error rollback and recovery. No economic claim.
- [x] M7 · Reconciled all 1,256 original evidence paths. All baseline checks retained. Final Python coverage 87.78% statements and 78.74% branches.

Last full pass at `9275842` with `scripts/local_check.sh` (Ruff, 1,738 tests and 25 browser checks). See [verification](docs/acceptance/EVENT_VERIFICATION.md), `.qa/{check,proof,latency,quality,shadow}-release.log`, `.qa/coverage.json` and `.qa/iaofflineuihbboel/result.json`. Tested transfer kit in `.qa/offline-90576cf17e0f/`.

Next steps require the operator. Follow [the runbook](docs/EVENTS.md) for feed and quote rights, authorized broker paper, a private webhook receipt, the 24-hour final-host observation and prospective market sessions. Keep measured source files fixed during observation. Live activation stays outside development.

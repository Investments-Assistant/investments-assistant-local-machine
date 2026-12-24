# Local event assistant · resumable checklist

Branch `goal/local-event-assistant`, base `59ad14d`, Alembic 0020 → 0021. Read the full untracked owner plan before changes. No private database, real account or live activation. Historical handoffs preserved.

- [x] M1 · Baseline 1,438 tests + 24 browser flows. No starting failures. Offline installation, WAN/DNS denial, cached chat, real model, restart and restore of 44 tables/sequences passed.
- [x] M2 · Source permissions, due polling, revision queue and quotes. Two public reads, 30 revisions, matched offline replay. See `docs/SOURCES.md`.
- [x] M3 · Original strict score 21/22. Corrected 22/22, all 22 negatives suppressed. Real GGUF checked 22 citations, 21 abstentions. See `.qa/event-quality.json`.
- [x] M4 · Scoped alerts and Discord mock. 100 visible headlines in 20 bursts, p95 display 1.061 s, attempt 0.801 s, assessment 15.855 s.
- [x] M5 · Standing mandate, simulator entry and exit, IBKR contract, browser preview, halt, costs and revocation. No actual broker write.
- [x] M6 · Chronological replay, shadow capture, model contention, 51-event backlog, disk error rollback and recovery. No economic claim.
- [ ] M7 · Consolidation and evidence index done. Finish full stable checks, reprove packaged replay, compare coverage and publish local operator guide.

Last passed `scripts/local_check.sh browser`, `scripts/local_check.sh latency` and focused broker, egress and recovery tests. Logs in ignored `.qa/{baseline/.qa/check.log,monitor-4.log,proof-f.log,event-timing.json,event-samples.json,event_replay.json,queue.log,egress2.log,authority_supplement2.log}`. First full pass invalidated two soak windows by concurrent source changes. Both passed on stable retry. Next inspect `.qa/check2.log` and offline proof. Keep source fixed during soak windows.

Separate operator evidence for permissioned feeds/entitlements, broker paper, real webhook, final-host 24 h and prospective sample. Live activation stays outside development.

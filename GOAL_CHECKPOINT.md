# Local event assistant · resumable checklist

Branch `goal/local-event-assistant`, base `59ad14d`, Alembic 0020 → 0021. Read the full untracked owner plan before changes. No private database, real account or live activation. Historical handoffs preserved.

- [x] M1 · Baseline 1,438 tests + 24 browser flows. No starting failures. Offline deployment, WAN denial, real GGUF, restart and restore of 44 tables/sequences passed.
- [x] M2 · Source permissions, due polling, revision queue and quotes. Public Fed and Techdirt reads in `docs/SOURCES.md`.
- [ ] M3 · Registry and factual alerts built. Verify held-out references and model abstentions.
- [x] M4 · Scoped alerts, Discord mock and burst timing, 100 events. p95 visibility 1.070 s, attempt 0.770 s, assessment 16.817 s.
- [ ] M5 · Standing mandate, simulator, IBKR contract and browser proof. Review denial coverage and halt.
- [ ] M6 · Chronological replay passed. Check operational recovery and shadow evidence.
- [ ] M7 · Consolidation and evidence index done. Finish full checks, capability review and operator guide.

Last passing commands `scripts/local_check.sh browser`, `scripts/local_check.sh latency` and staged offline proof. See ignored `.qa/{baseline/.qa/check.log,monitor-3.log,proof-e.log,event-timing.json,event-samples.json,event_replay.json}`. Next review integrated `scripts/local_check.sh` and complete M3. Separate operator evidence for permissioned feeds/entitlements, broker paper, real webhook, final-host 24 h and prospective sample. Live activation stays outside development.

# Home assistant Goal · engineering in progress

25 December 2026 · [Plan](Home_Investment_Assistant_Goal.md) · starting branch `main`, revision `61df9aa`. The untracked plan was already present. Preserve the earlier [event checkpoint](GOAL_CHECKPOINT.md).

Goal resumed. At entry only this checkpoint and the plan were untracked. Before any step requiring owner intervention or a protected machine window, save progress, pause the Goal and state the actual requirement, duration, permitted computer use and restart instructions. Do not spend tokens polling for the owner.

Preflight only. Docker Desktop responded, the exact PostgreSQL digest used by `scripts/local_check.sh` resolved locally, Poetry was present and the WSL filesystem reported 941 GiB free. The `investment-assistant:local` tag was absent. Check the existing offline kit and image provenance before deployment tests.

- Lock SHA-256 `47c0a1195cf3c203340f8b8a655d0d0d388b7d1952bede97a66a5db7b44f03f7`
- GGUF SHA-256 `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`

M0 complete. Disposable detached worktree .qa/home-baseline-hd_f2lp9 at 61df9aa ran scripts/local_check.sh. Source head 0021_event_monitor. Cached offline image 0d2b773b8ace387b8f26a5232ae9a198384952eba4ea7db0347813a03d53a477 matches the prepared kit. AC and battery sleep timeouts were zero. Docker daemon responded, Windows helper service was manual. Neither reboot nor clock continuity verified. Frozen synthetic holdout SHA-256 ea750ebed3be13252a6dd15ebb056f3a55cdc42fb0442cb091c9c7f27d76930c.

Candidate migration 0022_quote_expiry. M1–M6 in progress. H1–H4 pending. No owner services changed.

Carry the owner's storage requirement through M5. Verify quote expiry throughput above peak ingestion, restart-safe bounded cleanup, backlog and disk warnings, and an explicit lifecycle for news, deliveries, logs, reports, chat, backups and research evidence. Keep financial records and unresolved work protected. Exercise expiry and recovery with disposable data only.

## M0 · December 25
61df9aa passed 1,738 tests in 229 s and both browser sizes. Statements 13,058/14,875 (87.78%), branches 3,726/4,732 (78.74%). Fresh digest-pinned PostgreSQL, marker verified before migrations. No inherited DB URL. In a separate baseline run both named regressions failed as expected (Item 1.03 ignored, mixed outlook returned candidate buy). Registered timers exercised via tests/integration/home_trace_test.py. Recommend saw public and private, Auto saw public only. All three kept the fact and abstained on MODEL_TIMEOUT. No orders, reasons RECOMMEND and APPROVED_MANDATE_REQUIRED. Logs in .qa/home-trace.log and .qa/home-baseline-hd_f2lp9/.qa/results.log. Next run the candidate checks on isolated fixtures.

## M1–M6 · December 25 · integration checkpoint

Base 61df9aa plus workspace changes. Frozen source in `.qa/home-build-02`, soak fingerprint `d5580f273e0ae05683cc6a454628cd3c96fcb14e1ec748abfd7e846742396b7d`. Recheck with the `code_fingerprint()` helper in `scripts/soak_acceptance.py` before using its results. Do not copy .env or a DB. The Docker and model checks use prepared local artifacts only.

- M1. Four Compose variants and 66 focused ingress tests passed. Degraded TLS verification matched 44 restored tables and sequences. Restarted head 0022. Windows PowerShell parsed helper and mock, policy prevented executing the mock. No firewall change. Rechecked IEX after lease, newsletter permission inside worker, IBKR at queue and SDK entry, bank and Discord just before dispatch. 91 email, bank, collection and Discord tests plus 216 broker-related unit tests passed.
- M2–M3. 133 focused tests passed. Locked 40-example GGUF set matched 19 of 20 positives with no false alerts and 17 assessment abstentions. Missed an Intel finance chief retirement. See .qa/home-quality.json. The initial benchmark missed the first mock attempt target because stale edits kept a ten-second reservation. Recheck after cancellation fix.
- M4. 210 risk and shadow tests passed. First deployment rehearsal rejected opposite guidance for the same quarter. Keep the conflict and check an independent period for the exit. Synthetic forward sessions receive zero credit.
- M5. Full simulated quote day drained in 58 bounded batches. First load runs exposed concurrent PDF contention and blocking library initialization. With a single renderer and worker-side import, five reports, eight accepted plus two busy on overload, reconnect and 20 halts passed. See .qa/home-load3.log. The first 36-second observation exercised one restart, nine cycles, no failures. No 24-hour claim.
- M6. 146 refactor tests passed. The local ledger scan found 0 repeated 100-token blocks spanning 10 or more lines, down from 1. This is a local check. Frozen suite, offline restore and measurements in progress. Preserve failures and use new disposable outputs on retry.

Next check the current evidence, complete full verification and use [the home runbook](docs/acceptance/HOME_RUNBOOK.md). H1–H4 remain pending. No new deployment or owner changes.

## December 25 · frozen build 03

The first two development builds are superseded. Build 02 passed 1,821 tests, the browser checks, offline recovery and both model sets. Follow-up review found compact stale year labels, mixed or contingent forecast language, opposing same-period updates across publication days and an authority display that could hide blockers. Added regressions and corrected those cases before the next build.

Frozen candidate in `.qa/home-build-03` on 61df9aa with local changes, code fingerprint `e869ea1148e79ddacceaa8808c12a607a9fe6a1c6173f0497d99d1c0a5065707`. Deployment manifest `39cd866c9cca1b69185d42d4963cc231e7df853735b09a67fa2d9a7a6256d9e9`. A separate evidence reader and tests were added after suite collection. The runtime bytes are unchanged.

- Four Compose config profiles passed. Real isolated offline stack passed in `.qa/iaoffline335rvvsv/result.json` inside the build. No external attempts, five concurrent WSS, forgery denied, first entry and independent-period exit across restart. Cold start without the model still allowed alert, login and halt. Restored 44 tables and sequences. Combined app plus DB restart during concurrent testing took 18.602 seconds. Keep this timing separate from the H1 synthetic service restart budget.
- Locked holdout 19 correct of 19 alerts and 20 positives. Matched 19 duplicate pairs separately. One missed headline and 17 assessment abstentions. Replay 48 synthetic comparisons only. Sixteen additional boundary and authority tests and three observation reader tests passed.
- Next finish the running full suite, regression and event timings, then repeat isolated household and recovery checks. Preserve the final evidence directory for H1. Do not start a 24-hour observation before an owner-confirmed window.

## December 25 · owner checkpoint before H1

Use [the home verification report](docs/acceptance/HOME_VERIFICATION.md), [summarized results](docs/acceptance/evidence/home-local-20261225.json) and [operating guide](docs/acceptance/HOME_RUNBOOK.md). Build 03 on `61df9aa` is the current candidate. At verification time, local `main` was four commits behind the remote. No owner deployment, personal backup or network change was performed. Before any new observation, verify the fingerprint above, model and lockfile, matching app and migration bytes and current machine state. Source changes require revalidating affected results.

- 1,824 tests and 25 browser checks passed. Another 19 separate tests passed on the same runtime source. Combined Python coverage 14,361/16,198 statements and 4,154/5,206 branches. The 23 simulator dispatch and sale tests passed with strict runtime warnings. One async cancellation warning remains unexplained in the full run. Windows script policy prevented running the firewall mock.
- 40 locked rows and 44 regression rows passed their quality thresholds. The 100-event p95 measurements were 1.150 seconds to visible fact, 1.005 to mock attempt and 29.599 to local assessment. Zero misses, 100 abstentions. Held-out issuer metadata was supplied for official sources. The timing result establishes no accuracy or delivery to a phone.
- All three dedicated household trials passed. Maximum acknowledgement 165 ms rounded up, worst halt p95 118.48 ms. Keep the earlier overload failure on record. Lighter repeat of the same offline bundle in `.qa/iaofflineyuv0ys09/result.json` inside the build passed, combined restart 10.222 s, 44 tables and sequences matched again. The superseded builds retain logs and manifests. Their generated model copies and image archives were removed after digest checks. Build 03 retains its full offline kit.
- `.qa/home-observation.UKvp3tkF` in build 03 contains the 36-second rehearsal, nine samples and one restart. The independent reviewer correctly rejects it as 24-hour evidence. No long run has started.

**Next owner action** · Confirm a 24-hour uninterrupted window plus setup and cleanup. Leave Windows awake, plugged in with Docker Desktop and WSL running. Ordinary light use is fine. Avoid sleep, restarts, heavy workloads and changes to code, models or dependencies. Continuous internet is unnecessary for this synthetic tier. Resume the Goal only once ready. No firewall, account, webhook or trading change is required.

After confirmation, work inside `.qa/home-build-03`. Check for any existing runner and the host prerequisites. Start one `scripts/local_check.sh home-soak` on a new marked fixture and retain the output directory. Review with `.venv/bin/python scripts/review_home_observation.py .qa/home-observation.RUN_ID` on the same boot. Apply the [independent review](docs/acceptance/FINAL_HOST_HANDOFF.md#independent-terminal-review-and-retention). Preserve interrupted evidence. Never aggregate short windows. Keep H1 physical LAN, real household load, encrypted recovery and reboot tests separate. H2 needs dedicated permissions. H3 has zero accepted sessions. H4 remains closed pending broker eligibility, guaranteed zero costs and separate owner authority.

## Publication on 25 December

GitHub's `6805484` includes updated dependency and image pins. The recorded test counts and offline bundle apply to frozen build 03 before those updates. Keep the matching lockfile, model and prepared images together for the original H1 rehearsal. Rebuild and revalidate the refreshed runtime separately before treating it as verified. The local disposable PostgreSQL test launcher still uses its separately pinned cached image.

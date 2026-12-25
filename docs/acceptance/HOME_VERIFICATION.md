# Household engineering verification · 25 December 2026

The [home Goal](../../Home_Investment_Assistant_Goal.md) was exercised on this Windows / WSL2 computer. Use the [runbook](HOME_RUNBOOK.md) for storage, permissions, operation and the next tests. The results describe local fixtures. The household service has not been installed on the owner's database or opened to the LAN.

## What was measured

| Stage | Local evidence | Limits |
|---|---|---|
| M0 · Baseline | `61df9aa`, migration 0021. 1,738 tests and 25 browser checks. Reproduced the ignored SEC Item 1.03 and mixed-direction failures. The scheduler trace kept private events with the owner and preserved public facts through model timeout. | The baseline used a fresh marked PostgreSQL container. |
| M1 · Boundaries | All four loopback, LAN and offline Compose configurations passed validation. Production-mode tests covered allowlists, spoofed headers, signup and the controller token. The disposable TLS stack denied the unapproved peer with and without forged headers, allowed five WSS connections, denied external DNS and WAN probes and recorded zero app egress attempts. | Windows parsed the firewall helper and its mock. Script policy prevented running the mock. No firewall profile, router or trusted device was changed. Adapter revocation tests used doubles. |
| M2 · Collection | Integration tests exercised shared subscriptions, private imports, restart, duplicate and correction handling, provider failures and source eligibility. Calendar tests covered Lisbon display. The eight built-in issuers remain available. | The timing fixture injects a three-second publication delay. Real source delay and rights remain unknown. |
| M3 · Analysis | The 40-row frozen set produced 19 correct alerts, 0 false alerts and one missed Intel finance chief retirement. Precision 19/19 and recall 19/20. The model abstained on 17 and returned one candidate in each direction. No false official confirmation, unsupported numeric explanation or model error was observed. All 19 duplicate-wire variants matched their original identities. | Reviewed issuer sources supply an issuer identifier. Duplicates are deterministic repeats scored separately. The original 44 cases gave 22 correct alerts, no misses and 21 abstentions. Neither set establishes accuracy on live inputs. |
| M4 · Authority | The actual GGUF and simulator bought two shares, abstained on conflicting same-quarter guidance and exited on a separate period after restart. Tests covered owner isolation, confirmation, stale data, fee changes, expired permission, a halt during slow preparation, lost acknowledgements and recovery. Replay ran 48 synthetic comparisons. | No external account or orders. The replay verdict is insufficient evidence. [Practice, authority and campaign rules](HOME_EVENT_SAFETY.md) explain the distinction. |
| M5 · Lifecycle | A disposable full-day backlog drained 115,200 expired quotes in 58 bounded passes, retaining current observations. Cleanup capacity is 576,000 per day at five-minute intervals. App restart, storage pressure and source expiry are exercised separately. Missing-model cold start kept login, alerts and halt available and blocked model action. | The theoretical cleanup ceiling assumes every scheduled pass succeeds. Retention of financial evidence, backups and private content remains owner-controlled. |
| M6 · Verification | 1,824 tests passed with 45 warnings. 19 additional boundary, authority and observation checks passed separately. Chromium ran 25 checks at desktop and mobile sizes. Restoring to a second disposable database matched all 44 table and sequence entries. Ruff lint and formatting passed. | Application and test bytes checked against the frozen copy. The local backup was a fixture dump. An encrypted restore with the owner's keys is outside this rehearsal. |

### Timing and capacity

Twenty bursts of five used an actual local model, PostgreSQL, Chromium and a mock Discord endpoint. All 100 receipts reached the screen, first attempt and assessment within budget. There were zero timeouts, missing results or invalid responses. All 100 abstained with insufficient or conflicting evidence. The timing mix includes opposite changes for the same issuer. A distinct unavailable-model probe also abstained. The first attempt measures a local call to the mock. No phone was involved.

| Seconds | p50 | p95 | p95 target |
|---|---:|---:|---:|
| Synthetic publication to receipt | 3.009 | 3.022 | Injected |
| Receipt to visible fact | 0.827 | 1.150 | ≤2 |
| Receipt to first delivery attempt | 0.588 | 1.005 | ≤5 |
| Receipt to assessment | 13.796 | 29.599 | ≤60 |

Three dedicated loopback runs used real authentication, WebSockets, PostgreSQL and PDF generation with deterministic chat inference. Each completed five distinct reports and isolated feeds. Under ten simultaneous requests eight completed, two received an explicit retry and reconnect succeeded. The acknowledgement timer ends when the WebSocket client receives the event. Actual LAN display and in-process model contention require H1.

| Run | Maximum acknowledgement | Halt p95 over 20 requests | Process CPU | Peak RSS |
|---|---:|---:|---:|---:|
| 1 | 164.88 ms | 117.24 ms | 2.59 s | 230.2 MiB |
| 2 | 142.43 ms | 99.93 ms | 2.51 s | 231.1 MiB |
| 3 | 142.79 ms | 118.48 ms | 2.53 s | 231.3 MiB |

An earlier development build reached **460.38 ms** halt p95 during simultaneous regression, Docker and inference tests, exceeding 250 ms. Heavy competing workloads can impair responsiveness. The frozen Docker database plus app restart took **18.602 s** under contention and **10.222 s** on the lighter repeat with the same image and model. The separate 36-second service rehearsal completed nine cycles with one 1.163 s restart. The independent evidence reader rejected it as a 24-hour observation.

### Quality scope

| Python coverage | Statements | Branches |
|---|---:|---:|
| Baseline | 13,058 / 14,875 (87.78%) | 3,726 / 4,732 (78.74%) |
| Frozen suite and browser | 14,328 / 16,198 (88.46%) | 4,133 / 5,206 (79.39%) |
| Including 19 supplemental checks | 14,361 / 16,198 (88.66%) | 4,154 / 5,206 (79.79%) |

The suite emitted a runtime warning about an unawaited database cancellation. All 23 simulator dispatch and sale tests passed in isolation with runtime and unraisable exceptions treated as errors. The full-suite warning remains unresolved.

The account ledger had one repeated block at baseline and none in the candidate using exact 100-token Python windows spanning at least ten lines. The scan is limited to `src/execution/account_events.py`. Browser behavior is checked separately from Python coverage. No new hosted SonarQube analysis was requested. Uncovered paths and broader cleanup remain. The regression results provide no guarantee of zero defects.

## Reproduction and owner acceptance

Use the [checkpoint](../../HOME_GOAL_CHECKPOINT.md) for the frozen path and [sanitized evidence](evidence/home-local-20261225.json) for the hashes, counts and test commands. Keep logs, credentials, dumps and the model outside Git. Run from the local project with the cached dependencies, digest-pinned images and model already prepared. Run the household check separately from competing heavy jobs.

| Gate | State on 25 December | Outstanding |
|---|---|---|
| H1 | Pending | Owner-approved 24-hour window. Check physical trusted and denied devices, TLS, WAN recovery, actual bandwidth, real-model household load, Windows reboot without a terminal, sleep, time, cooling, disk and encrypted restore. Follow the [host handoff](FINAL_HOST_HANDOFF.md). |
| H2 | Pending | Approved free terms, owner contact, selected symbols, live source delay and optional private Discord receipt and edit. |
| H3 | Pending | Zero genuine forward sessions credited. Freeze the plan before observation, review at 20 and 40, and require at least 60 qualifying sessions plus sufficient events. |
| H4 | Blocked | No verified broker eligibility, data rights, gateway lifecycle, guaranteed zero fees or paper authorization. Leave external execution off. |

No 24-hour observation, connected trial, real order, personal data migration or network change was performed.

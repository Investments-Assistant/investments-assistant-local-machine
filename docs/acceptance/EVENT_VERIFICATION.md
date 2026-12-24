# Local event acceptance · 24 December 2026

[Operating guide](../EVENTS.md) · [Resumable checkpoint](../../GOAL_CHECKPOINT.md) · [Earlier evidence](EVIDENCE_INDEX.md)

Scope is the local engineering build on `goal/local-event-assistant`, starting at `59ad14d`. Broker tests use disposable fixtures. Service spend was €0. No user database, connected order, Discord channel, paid snapshot or live activation was used.

## Reproduce the checks

From the repository root, use the Poetry lock with development dependencies, Playwright Chromium with its Linux libraries, OpenSSL and a local Docker daemon with the pinned PostgreSQL image cached. The test command binds a fresh database to a random loopback port, creates a random disposable marker, verifies it, migrates to head and removes the container on exit. The suite never selects a personal database. Leave the source unchanged while measuring the soak windows. No SonarCloud token or hosted runner is needed.

| Run | Evidence in ignored `.qa/` |
|---|---|
| `scripts/local_check.sh` | Ruff without fixes, pytest XML, browser evidence and combined Python line and branch counts in `coverage.json`. |
| `scripts/local_check.sh tests/integration/event_pipeline_test.py` | Four targeted database tests, including injected disk exhaustion, in `queue.log` on this run. Any focused pytest arguments work. |
| `scripts/local_check.sh browser` | Real Chromium and PostgreSQL with deterministic inference. See `browser-evidence/` including desktop and mobile captures. |
| `poetry run python scripts/verify_offline.py` | [Prepare the local runtime and transfer kit](../OFFLINE.md). The verifier creates independent disposable deployments. Inspect the printed directory for `result.json`, `replay.json` and both screenshots. |
| `poetry run python scripts/verify_event_quality.py` | Frozen labels, real model, stale bid and ask, server-bound facts and references in `event-quality.json`. |
| `scripts/local_check.sh latency` | 100 warmed real-model events plus the unavailable control. Inspect `event-timing.json` and `event-samples.json`. |
| `poetry run python scripts/replay_events.py > .qa/event_replay.json` | Frozen [chronological comparison](EVENT_EXECUTION.md) with no downloads or writes to a broker. |
| `scripts/local_check.sh shadow` then `OFFLINE=true scripts/local_check.sh shadow --replay` | The first command makes the two [reviewed public reads](../SOURCES.md) when enabled. The second uses the saved `shadow.json` with network access denied. |
| `python3 scripts/evidence_inventory.py` | Reconstructs all 1,256 original paths and byte hashes. Retained 1,252 originals, 767 literally referenced names. |

This host used Linux x86-64 on WSL2, Poetry 2.5.3, Python 3.14.4, pytest 9.0.3, Docker 29.10.2 and Compose 5.8.1. Browser dependencies were staged privately in `.qa/browser-libs` on this computer. The local script includes their library path when present. CI still runs its separate tiers. No JS coverage percentage is inferred from Python coverage.

## Deployment and recovery

At `7b772a5`, the transfer kit was loaded into a fresh loopback project. PostgreSQL 16.15 reached `0021_event_monitor`. Python 3.12.16 and llama-cpp-python 0.3.20 served Chromium 151.0.7922.34. First boot and restart both denied external DNS and independent WAN probes. The app returned ENETUNREACH. Browser and app recorded zero normal external attempts. This measures the test deployment and page, excluding unrelated host processes. See `.qa/iaoffline4lce33pb/result.json` and `.qa/proof-g.log`.

The browser logged in, imported a private fictional release and a quote, read the sourced alert and ran the real GGUF. The simulator bought two NVDA shares for USD 200. After restart the stale quote, history and position remained. A second release closed the position at USD 99.95 per share, leaving USD 999.90. Stored-news chat retained one then two source records. All 48 packaged replay comparisons matched byte for byte. Stop, database restart and app readiness took 0.841, 2.896 and 6.496 seconds respectively. All 44 table and sequence checks matched after dump and restore.

| Staged item | SHA-256 |
|---|---|
| Manifest | `997ebc34996668692e9ee27449629b2149abd1791ba8bd350e2d75aa7e7a8e12` |
| Application image | `ede2cc22ad88d72f03ae9ae944aa5ebe7c97473e13a5de2b22a1149235cc5516` |
| PostgreSQL image | `721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea` |
| Nginx image | `df221db836e1754089190208cee7eeda94f233197056426eda74a43ab1abeac2` |
| Qwen2.5 1.5B Instruct Q4_K_M | `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e` |
| Replay report | `d69219f9ba603758c04fa9a03af87898e0e63a86771b8f3c60bfd7d7b78f3cde` |

## Quality and measured latency

The existing local GGUF used four CPU threads, 4,096 context tokens and zero GPU layers. The first structured benchmark passed 9/9 tasks, with 1.628 s median and 2.517 s p95. Run `poetry run python scripts/benchmark_model.py --model models/qwen2.5-1.5b-instruct-q4_k_m.gguf --threads 4 --structured --repetitions 3 --output .qa/gguf.json`. The smaller model met the engineering gates. No larger model was acquired.

The [44 labels](../../tests/fixtures/material_holdout.tsv) were frozen in `254592a` before tuning. On four issuers, the initial strict issuer-plus-status result was 21 true positives, one false positive and one miss, giving 95.45% precision and recall. “Bring its former CEO back” was misread as advocacy. Narrowing the pattern fixed the error. The rerun on the same set classified all 22 material headlines and suppressed all 22 confounders. No false official confirmations. The second score is a regression result on known labels. All 22 real-model assessments linked the correct revision, retained the exact headline, and identified the two-day-old 8% midpoint move as stale. There were 21 abstentions, one candidate buy and no model failures. A candidate does not grant trading permission. Copied wires, mutable roles, accessions, denials, corrections, stale prices, malformed output, instruction-like text and a false candidate on a leadership change have separate regression checks. An unresolved competitor generated zero decisions in PostgreSQL.

The warmed WSL2 CPU4 run used the actual scheduler and database, a 1440 × 1800 Chromium viewport and an in-memory Discord transport. Twenty batches of five were drained sequentially. The first animation frame with an unobscured headline at the sampled screen point defined visibility. The synthetic publication time was about three seconds before receipt. The HTTP acknowledgement measures the mock only.

| Interval in seconds | p50 | p95 | Local p95 target |
|---|---:|---:|---:|
| Publication to local receipt | 3.0047 | 3.0072 | Synthetic |
| Receipt to visible headline | 0.7102 | 1.0611 | ≤2 |
| Receipt to first Discord attempt | 0.4480 | 0.8011 | ≤5 |
| Attempt to mock acknowledgement | 0.00046 | 0.00060 | — |
| Receipt to assessment start | 6.7841 | 13.1668 | — |
| Receipt to completed assessment | 9.6076 | 15.8552 | ≤60 |

No misses, timeouts or invalid outputs across the 100 timed events. Sixty abstentions. In the separate unavailable-model case the fact appeared in 0.837 s and the assessment abstained in 0.715 s. The clock starts at local receipt and excludes upstream discovery. Real delivery and phone latency are unmeasured.

**Example trace** from `event-samples.json`, row 0. Synthetic issuer “NVIDIA raises guidance in scenario 0” was published at 04:35:43.578724 UTC and received at 04:35:46.588065 UTC on 24 December. Revision `756f3f5c-90d9-4bf2-90e5-1995bb91e631` created alert `606d143f-63e8-4cd9-8357-1d5066b9b542`, visible after 0.902 s. The assessment referenced this revision and returned candidate buy after 3.501 s. The decision was RECOMMEND with no order.

The independent [shadow observation](../SOURCES.md) captured 20 Federal Reserve and 10 Techdirt revisions on 24 December. One request per host used 1/144 of each daily budget. The offline replay matched all 30, with zero eligible alerts, quote sessions, orders or deliveries. [The synthetic comparison](EVENT_EXECUTION.md) had three holdout sessions per regime and per symbol. Net news-strategy returns were −0.036% flat, −0.630% falling and +0.560% rising. These figures and the shadow capture provide insufficient evidence of performance.

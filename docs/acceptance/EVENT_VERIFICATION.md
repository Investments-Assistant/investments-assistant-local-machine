# Local event acceptance · 24 December 2026

[Operating guide](../EVENTS.md) · [Resumable checkpoint](../../GOAL_CHECKPOINT.md) · [Earlier evidence](EVIDENCE_INDEX.md)

Scope is the local engineering build on `goal/local-event-assistant`, from `59ad14d` through `9275842` (application `6bdd202`). Broker tests use disposable fixtures. Service spend was €0. No user database, connected order, Discord channel, paid snapshot or live activation was used. The local engineering checks passed. Connected and prospective evidence is listed separately below.

## Reproduce the checks

From the repository root, use the Poetry lock with development dependencies, Playwright Chromium with its Linux libraries, OpenSSL and a local Docker daemon with the pinned PostgreSQL image cached. The test command binds a fresh database to a random loopback port, creates a random disposable marker, verifies it, migrates to head and removes the container on exit. The suite never selects a personal database. Leave the source unchanged while measuring the soak windows. No SonarCloud token or hosted runner is needed.

| Run | Evidence in ignored `.qa/` |
|---|---|
| `scripts/local_check.sh` | Ruff without fixes, pytest XML, browser evidence and combined Python line and branch counts in `coverage.json`. |
| `scripts/local_check.sh tests/integration/event_pipeline_test.py` | Eight targeted database tests, including simulated disk exhaustion. See `branches.log` for the targeted run with dispatch and IBKR. Any focused pytest arguments work. |
| `scripts/local_check.sh browser` | Real Chromium and PostgreSQL with deterministic inference. See `browser-evidence/` including desktop and mobile captures. |
| `poetry run python scripts/verify_offline.py` | [Prepare the local runtime and transfer kit](../OFFLINE.md). The verifier creates independent disposable deployments. Inspect the printed directory for `result.json`, `replay.json` and both screenshots. |
| `poetry run python scripts/verify_event_quality.py` | Frozen labels, real model, stale bid and ask, server-bound facts and references in `event-quality.json`. |
| `scripts/local_check.sh latency` | 100 warmed real-model events plus the unavailable control. Inspect `event-timing.json` and `event-samples.json`. |
| `poetry run python scripts/replay_events.py > .qa/event_replay.json` | Frozen [chronological comparison](EVENT_EXECUTION.md) with no downloads or writes to a broker. |
| `scripts/local_check.sh shadow` then `OFFLINE=true scripts/local_check.sh shadow --replay` | The first command makes the two [reviewed public reads](../SOURCES.md) when enabled. The second uses the saved `shadow.json` with network access denied. |
| `python3 scripts/evidence_inventory.py` | Reconstructs all 1,256 original paths and byte hashes. Retained 1,252 originals, 767 literally referenced names. |

This host used Linux x86-64 on WSL2, Poetry 2.5.3, Python 3.14.4, pytest 9.0.3, Docker 29.10.2 and Compose 5.8.1. Browser dependencies were staged privately in `.qa/browser-libs` on this computer. The local script includes their library path when present. CI still runs its separate tiers. No JS coverage percentage is inferred from Python coverage.

## Deployment and recovery

The transfer kit staged under `.qa/offline-90576cf17e0f/` was loaded into a fresh loopback project. PostgreSQL 16.15 reached `0021_event_monitor`. Python 3.12.16 and llama-cpp-python 0.3.20 served Chromium 151.0.7922.34. First boot and restart both denied external DNS and independent WAN probes. The app returned ENETUNREACH. Browser and app recorded zero normal external attempts. This measures the test deployment and page, excluding unrelated host processes. See `.qa/iaofflineuihbboel/result.json` and `.qa/proof-release.log`.

The browser logged in, imported a private fictional release and a quote, read the sourced alert and ran the real GGUF. The simulator bought two NVDA shares for USD 200. After restart the stale quote, history and position remained. A second release closed the position at USD 99.95 per share, leaving USD 999.90. Stored-news chat retained one then two source records. All 48 packaged replay comparisons matched byte for byte. Stop, database restart and app readiness took 1.406, 3.415 and 12.317 seconds respectively, 17.137 seconds overall before rounding. All 44 table and sequence checks matched after dump and restore.

| Staged item | SHA-256 |
|---|---|
| Manifest | `5a0eb3e0f543e6a234157059f6e6b3eef142260c0d3ae30908faa9ecb8c46e08` |
| Application image | `0d2b773b8ace387b8f26a5232ae9a198384952eba4ea7db0347813a03d53a477` |
| Application files | `02823e6fe11ea0eb88082f3b86960ae594642801e03d37750e0d4bd2dc9eeec6` |
| Dependency lock | `47c0a1195cf3c203340f8b8a655d0d0d388b7d1952bede97a66a5db7b44f03f7` |
| PostgreSQL image | `721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea` |
| Nginx image | `df221db836e1754089190208cee7eeda94f233197056426eda74a43ab1abeac2` |
| Qwen2.5 1.5B Instruct Q4_K_M | `6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e` |
| Replay report | `d69219f9ba603758c04fa9a03af87898e0e63a86771b8f3c60bfd7d7b78f3cde` |

## Quality and measured latency

The existing local GGUF used four CPU threads, 4,096 context tokens and zero GPU layers. The first structured benchmark passed 9/9 tasks, with 1.628 s median and 2.517 s p95. Run `poetry run python scripts/benchmark_model.py --model models/qwen2.5-1.5b-instruct-q4_k_m.gguf --threads 4 --structured --repetitions 3 --output .qa/gguf.json`. The smaller model met the engineering gates. No larger model was acquired.

The [44 labels](../../tests/fixtures/material_holdout.tsv) were frozen in `254592a` before tuning. Their SHA-256 is `77e95e1b61ff9bd8fa0f2e5e9326ae08ab9ff14077a1048b93c9ed45126c1db3`. See `.qa/quality-release.log`. On four issuers, the initial strict issuer-plus-status result was 21 true positives, one false positive and one miss, giving 95.45% precision and recall. “Bring its former CEO back” was misread as advocacy. Narrowing the pattern fixed the error. The rerun on the same set classified all 22 material headlines and suppressed all 22 confounders. No false official confirmations. The second score is a regression result on known labels. All 22 real-model assessments linked the correct revision, retained the exact headline, and identified the two-day-old 8% midpoint move as stale. There were 21 abstentions, one candidate buy and no model failures. A candidate does not grant trading permission. Copied wires, mutable roles, accessions, denials, corrections, stale prices, malformed output, instruction-like text and a false candidate on a leadership change have separate regression checks. An unresolved competitor generated zero decisions in PostgreSQL.

The warmed WSL2 CPU4 run in `.qa/latency-release.log` used the actual scheduler and database, a 1440 × 1800 Chromium viewport and an in-memory Discord transport. Twenty batches of five were drained sequentially. The first animation frame with an unobscured headline at the sampled screen point defined visibility. The synthetic publication time was about three seconds before receipt. The HTTP acknowledgement measures the mock only. Percentiles use nearest ranks. The full suite, deployment proof and quality benchmark overlapped portions of this run.

| Interval in seconds | p50 | p95 | Local p95 target |
|---|---:|---:|---:|
| Publication to local receipt | 3.0065 | 3.0128 | Synthetic |
| Receipt to visible headline | 0.7437 | 1.1040 | ≤2 |
| Receipt to first Discord attempt | 0.4652 | 0.8028 | ≤5 |
| Attempt to mock acknowledgement | 0.00057 | 0.00079 | — |
| Receipt to assessment start | 7.1940 | 15.7784 | — |
| Receipt to completed assessment | 10.3988 | 19.1282 | ≤60 |

Across 100 timed events there were 60 abstentions and zero misses, timeouts or invalid outputs. In the separate unavailable-model case the fact appeared in 0.250 s and the assessment abstained in 0.401 s. The clock starts at local receipt and excludes upstream discovery. Real delivery and phone latency are unmeasured.

**Example trace** from `event-samples.json`, row 0. Synthetic issuer headline “NVIDIA raises guidance in scenario 0” was published at 18:04:13.896771 UTC and received at 18:04:16.913055 UTC on 24 December. Revision `9d3a995e-c810-4326-ad4d-24c436ceeccb` created alert `2a6196b4-e363-4a0f-b6c5-727a2246f96c`, visible after 0.744 s. The assessment referenced this revision and returned candidate buy after 4.914 s. The decision was RECOMMEND with no order.

The independent [shadow observation](../SOURCES.md) captured 20 Federal Reserve and 10 Techdirt revisions on 24 December. One request per host used 1/144 of each daily budget. The offline replay in `.qa/shadow-release.log` matched all 30, with zero eligible alerts, quote sessions, orders or deliveries. [The synthetic comparison](EVENT_EXECUTION.md) had three holdout sessions per regime and per symbol. Net news-strategy returns were −0.036% flat, −0.630% falling and +0.560% rising. These figures and the shadow capture provide insufficient evidence of performance.

## Test coverage and regression review

The baseline came from a clean archive of `59ad14d` using the local harness, same lock and disposable database procedure. On the final tree, the focused commands passed Ruff, 61 news, analysis and research replay tests, and 75 runtime and submission journal tests. See `.qa/focus-release.log`. The baseline had no failures. To repeat the focused checks, run the following from the checkout.

```sh
poetry run ruff check --no-fix src/news src/execution
poetry run pytest -q tests/unit/news_sources_test.py tests/unit/news_analysis_test.py tests/unit/research_replay_test.py
scripts/local_check.sh tests/integration/news_runtime_test.py tests/integration/broker_submission_journal_test.py
```

The Python coverage totals combine pytest with the instrumented Chromium server. Count covered statements and covered branches separately using `coverage.json`. Compare JUnit class and test names in `pytest.xml`, including parameter values. The baseline files are under `.qa/baseline/.qa/`. Current outputs are under `.qa/`. Different code and branch instrumentation make the earlier public CI percentage an unsuitable baseline.

| Scope | Paths | Covered statements | Covered branches |
|---|---:|---:|---:|
| Baseline | 148 | 10,686 / 12,490 (85.56%) | 2,950 / 3,910 (75.45%) |
| Current, same paths | 148 | 10,888 / 12,663 (85.98%) | 3,043 / 4,004 (76.00%) |
| New paths | 24 | 2,170 / 2,212 (98.10%) | 683 / 728 (93.82%) |
| Current, all paths | 172 | 13,058 / 14,875 (87.78%) | 3,726 / 4,732 (78.74%) |

The integrated run at `9275842` passed **1,738 tests** and **25 Chromium checks**, up from 1,438 and 24. Every original test name, browser check and measured source path was retained. The baseline had 43 dependency warnings. The final run had 42 across the same four deprecation categories. The desktop and mobile viewports were 1440 × 1000 and 390 × 844. The headless Linux font set rendered some existing sidebar emoji as boxes. The labeled controls remained usable. There were no unexpected console errors, broker connections or external orders. The fixture intentionally exercises HTTP 409 and 503 responses. See `.qa/check-release.log`, `.qa/browser-evidence/monitor-desktop.png` and `.qa/browser-evidence/halted-mobile.png`.

The combined run exercised all 95 explicit `raise PolicyDenied` sites across `src/execution/event_*.py`. The strategy and reconciliation modules reached full statement and branch coverage. The successful live activation branch was deliberately left unexecuted. Line execution alone cannot establish that every combination of broker responses is safe.

Two intermediate observations failed the code fingerprint guard when the source changed during a measured window. Both passed with the source fixed. A browser failure exposed a race between initial login, profile loading and a simulated provider outage. The browser now waits for authenticated connection and workspace readiness before intercepting provider responses. Later review found two consent issues. A changed forward record now clears both approval checkboxes, even if its displayed figures are identical. A rotated webhook can no longer display an old receipt as a new test. See `182a680`, `52dee00` and `6bdd202`.

## What the tests establish

| Area | Verification and scope |
|---|---|
| Local boundaries | [Adapter gates](../../tests/unit/offline_gate_test.py) and [boundary tests](../../tests/unit/offline_boundaries_test.py) exercise disabled reads, uncertain entitlements, redirects, failures and concurrent quotas. [Bank calls](../../tests/integration/expense_budget_test.py) also stop after a payment challenge. The separate deployment proof above tests actual connectivity. |
| Source collection | [Collection tests](../../tests/integration/collection_runtime_test.py) use NVIDIA and Intel release fixtures, SEC accessions, macro and publisher feeds and a separately entitled mock IEX stream. They cover two users, changed consent, duplicate workers, conditional reads, amendments, rate limiting, daily exhaustion and payment suspension. [Source contracts](../../tests/unit/source_collection_test.py) and [the rights record](../SOURCES.md) distinguish those fixtures from the two public feeds actually read. |
| Findings and delivery | [Queue tests](../../tests/integration/event_pipeline_test.py) check owner isolation, holdings, duplicate suppression, private rehearsals, invalid publication dates, expired evidence, lost leases and consent withdrawn during assessment. [Discord tests](../../tests/integration/discord_delivery_test.py) cover an encrypted owner-bound destination, POST and PATCH, returned IDs, atomic rollback, retries on 429, revocation, expired digests, uncertain receipts and restart without resending. Test messages expire separately. |
| Trading controls | [The real browser exercise](../../scripts/monitor_browser.py) observes a priced Recommend proposal with zero automatic orders. Auto rejects an unknown fee and a USD 1 fee against a zero ceiling, then buys and sells two simulated shares on distinct eligible releases. The second account stays isolated. Revocation, reapproval and a persisted daily halt cannot revive earlier orders. The forward consent form uses an entirely intercepted browser context. [Dispatch tests](../../tests/integration/event_dispatch_test.py) exercise cookies, CSRF, explicit confirmation, duplicate requests, mode changes, timers and competing workers. |
| Broker authority | [Strategy](../../tests/unit/event_strategy_test.py), [grants and receipts](../../tests/unit/event_broker_test.py) and [journal integration](../../tests/integration/event_ibkr_test.py) check limits, paper and live mismatches, missing authority, absence of an enforceable fee, payment and entitlement restrictions, stale leases, conflicting IDs, superseded evidence, dropped acknowledgements, partial and late fills, cancellation and reconciliation. The tests use injected TWS callbacks. Live enablement was never set. The acceptance check on a proposed strategy version is exercised independently with synthetic inputs. |
| Replay and recovery | [Event-time tests](../../tests/unit/event_replay_test.py) cover Friday news first fetched Monday, Sunday advocacy, public confirmation, duplicate syndication, an already reflected jump and a second company's denial. [Inference lifetime](../../tests/unit/inference_lifetime_test.py) and [assessment tests](../../tests/unit/event_assessment_test.py) exercise contention, bounded admission, worker cancellation, clock jumps and deadlines. Injected PostgreSQL disk-full error `53100` rolled back all work. Restarting processing drained the latest 50 revisions first and the final one next, with 51 distinct alerts. No physical disk was exhausted. |

## Maintenance and remaining operator evidence

- The [evidence index](EVIDENCE_INDEX.md) maps four exact duplicate files to retained originals, preserves the historical checkpoint byte for byte and documents the reference scan. New raw evidence stays in ignored `.qa/`. All 13 manifest entries for the final bundle were rehashed. Four superseded proof bundles had duplicate model copies and cached image archives removed after checking the hashes, Docker image IDs and successful run records. This reclaimed 7.23 GiB. See `.qa/retired-staging.log`.
- [Characterization checks](../../tests/unit/news_shared_test.py) preceded the shared [registry, parser and keyword rules](../../src/news/registry.py). The two news paths keep separate permissions, fetch caps and projections. New behavior uses event modules, small routers and a dedicated browser script. Existing chat and tool contracts, the daily replay, migrations and CI tiers remain in place.
- The [MCP client](../../config/mcp/setup.md) remains optional. The local Docker package does not require that extra. The legacy `scripts/setup.sh` and `scripts/pi_deploy.sh` reference each other and perform Pi-specific setup. They were retained and were never executed. The obsolete MIT package claim was removed. The root [LICENSE](../../LICENSE) still contains the AGPL text. The owner needs to confirm the intended license before any licensing change.
- **Source permissions** remain necessary for actual issuer polling, SEC contact identity and an entitled quote feed. [The manifest](../SOURCES.md) lists the evidence needed for each. Unverified rights or costs leave a source unavailable.
- **Discord** needs an owner-configured private test destination and [a new matching receipt](../DISCORD.md). No webhook was contacted.
- **IBKR paper** needs explicit test permission, the correct authenticated session, qualified contracts, free API rights and enforceable fee bounds. [The activation and recovery procedure](EVENT_EXECUTION.md) describes the checks. No external order was attempted. Live activation is a separate owner decision after reviewing forward results and limits.
- **Final-host verification** requires the designated computer, continuous [24-hour observation](FINAL_HOST_HANDOFF.md), thermal and clock checks, WAN denial during part of the window and new host latency measurements. **Prospective performance** needs approved feeds, executable quotes and observations over time. The [proposed 60-session window](FORWARD_OBSERVATION.md) is still open. Neither a passing replay nor a local latency result establishes investment performance.

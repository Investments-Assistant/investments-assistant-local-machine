# Event controls and local forward observation

## Operating boundaries

The default destination is local. Review the active owner, mode, mandate, expiry, symbol status, outstanding orders, last reconciliation and earlier holdings before enabling an automatic simulator allocation. A proposal still requires an explicit confirmation. Changes of mode, monitoring, mandate or scope invalidate earlier signals. Guidance v1 remains available for historical replay. New approvals and submissions use guidance v2.

The event risk job checks approved mandates every minute. It marks allocated shares at the fresh bid, keeps the previous close across UTC days and warns locally when prices are missing or stale, when an order needs review and within 24 hours of expiry. A stale price leaves the prior equity and mark time visible. A marked loss halt stays in force after prices recover. An expired or revoked allocation retains its own holdings. Revocation does not cancel an outstanding order. Reconcile it and review holdings separately before replacing authority.

The worker makes no trades. Simulator marks use the owner's observations. External marks additionally require the approved account, active monitoring, permitted gateway, matching holdings and an open session. Dispatch retains the decision claim while releasing temporary owner and consent locks before slow gateway reads. The short transaction after sampling checks authority, evidence, account and inventory again. A durable intent precedes any handoff. A missing acknowledgement requires reconciliation. Neither a stale intent nor a reconnect triggers another submission.

## Hypothetical comparison

The authenticated browser can request `GET /api/authority/shadow?symbol=NVDA`. It reads only the last 24 hours of permitted findings, model outcomes and that owner's observations. This comparison writes no decision, calls no model or external service, and creates no trading authority. It uses at most 500 revisions and 5,000 quotes per run. Larger inputs are rejected.

The common paths start with $1,000 in hypothetical USD cash, $250 per order, $500 per position, $100 daily loss and $150 drawdown limits. A guidance event needs a same-venue, same-feed midpoint observed and received before publication, at most 15 minutes old. The current two-sided mark must follow publication. Fills need a further observation at least one second after the decision, before quote expiry, covering the whole quantity within the limit. The calculation uses observed spreads, one basis point of adverse slippage, cent rounding and a hypothetical zero commission. Unknown halt state, insufficient liquidity, ambiguous lot sizes or a missing reference prevent a qualifying event fill. IEX-only observations cannot prove executable liquidity or broker entitlement.

Cash, capped buy-and-hold, guidance rules and guidance plus recorded local analysis use the same timeline. Rules may decide on receipt. The local branch waits for its recorded assessment. Returns and drawdown are percentages. Costs are USD and include spread, slippage and fees. A hypothetical result says nothing about actual returns or the execution of a broker order.

## H3 campaign remains pending

Start only after approval of the [forward plan](FORWARD_OBSERVATION.md), the data rights, the installation and the sample minima. No campaign starts at application startup. The commands below describe a future owner-authorized run inside the local Linux or WSL application environment. The isolated public probe and its `--replay` option remain separate. Campaign commands read the configured local database in a read-only transaction. They never start a feed, webhook or broker connection.

Choose one owner and one symbol per campaign. Set `JOURNAL` to a new private file on persistent local storage, `OWNER` to the active monitoring account ID, `SYMBOL` to the approved symbol, `EVENTS` to the agreed minimum number of eligible local decisions, and `QUOTES` to the agreed minimum usable observations per session (3–5,000). Freeze a stable model file, source rules, registry and build before the first exchange open.

```sh
poetry run python scripts/shadow_observation.py --campaign "$JOURNAL" --phase start \
    --owner "$OWNER" --symbol "$SYMBOL" --minimum-eligible "$EVENTS" --min-quotes "$QUOTES"
```

Schedule the capture once after each XNYS close and before the UTC day ends. It processes same-day, public, non-manual findings and non-manual quote observations that are still permitted. Late retries preserve already recorded days. Missed sessions become explicit gaps. A changed plan, model, build, consent or source set prevents continued capture under the same plan.

```sh
poetry run python scripts/shadow_observation.py --campaign "$JOURNAL" --phase record --owner "$OWNER"
poetry run python scripts/shadow_observation.py --campaign "$JOURNAL" --phase report
```

After sessions 20 and 40, review coverage, errors and missing data without adjusting the strategy. Continue only after recording the owner's quality review.

```sh
poetry run python scripts/shadow_observation.py --campaign "$JOURNAL" --phase review
```

Each journal holds at most 60 scheduled sessions and two reviews, capped at 256 KiB. Only plan metadata, timestamps, hashes, aggregate results, failure counts and hypothetical carry balances persist. Source text and raw quotes remain under the application's normal retention rules. Keep the journal and the final digest in independently protected local storage. A failed integrity check requires investigation or a verified restore. The hash chain detects accidental changes. A trusted deployment operator must protect both the journal and grant against replacement.

At 60 sessions, review the complete report. Gaps, inadequate samples, a missing completed local trade or buy-and-hold fill, or a halted local portfolio leave evidence inconclusive. Development, disposable and synthetic runs get zero forward credit. The current IEX-only feed lacks the required halt and liquidity evidence, so it cannot complete this gate. A reviewable result grants no permissions and provides no proof of profitability.

For any later, separately approved review, the server checks the independent deployment file named by appending `.forward.jsonl` to the configured broker grant filename. It checks the campaign hash, timestamps, owner, symbol, strategy, review checkpoints and recomputed summary against the grant's `forward` object and requires explicit acceptance of that summary. The grant cannot self-certify its session count. H4, matching broker permissions, zero guaranteed cost, fresh evidence, account reconciliation, all risk controls and the separate deployment switch still apply. No external acceptance was exercised by these fixtures.

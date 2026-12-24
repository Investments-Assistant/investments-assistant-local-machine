# Event orders and event-time replay

**Development state** — no connected broker permission, no verified paper receipt and no live activation. The migration adds an owner-scoped mandate and one decision per owner and revision. The existing [offline submission fixture](BROKER_SUBMISSION_CONTRACT.md) keeps its disposable database guard. The central event execution service uses the same durable intent, handoff transition, attempt reference and event tables. Broker tools, chat and MCP cannot call the write path.

## Use the simulator first

1. Sign in to the local UI and choose **Alerts**. Enable monitoring, select a watchlist or discovery, and save. Choose **Local simulator** and explicitly approve the symbols, cash allocation, limits and review period shown. Approval lasts seven days by default. The API accepts a timezone-aware expiry up to 30 days. The global symbol, order and daily loss caps still apply.
2. Start in **Recommend**. Import an entitled observation or a local test fixture with an explicit reference price. A qualifying finding may produce a timed proposal. Review its account, side, quantity, limit and fee before confirmation. Confirmation reacquires authority, rejects changed economics and cannot extend the displayed expiry. Switching to Auto cannot submit an earlier proposal.
3. **Auto** evaluates fresh findings against the current saved mandate and daily halt. Synthetic regular-session quotes support disconnected tests, even outside actual trading hours. The simulator fills eligible limit orders against the displayed bid or ask and applies the supplied fee. Its ledger is separate from other practice accounts. A missing allocation gives the assistant zero executable capital.

### What qualifies

The frozen `guidance-v1` strategy is long-only and USD-only. A verified, attributable issuer raising guidance and a matching candidate assessment are both required for entry. A matching cut or withdrawal is an invalidation exit. The timer reviews held positions after five calendar days, with fresh quotes and the same limits. No shorting, borrowing, implicit FX, averaging down or after-hours execution is supported. A strategy position can only be sold from its own mandate.

At decision time, publication must be within the last 15 minutes and local receipt within the last two minutes. Entry requires an ask no more than 2% above the reference. The default spread cap is 50 basis points, quote age 30 seconds, and frequency four orders per UTC day. The defaults are adjustable within the mandate schema. Decimal sizing takes the tightest of settled cash, remaining allocation, position and order headroom after the fee allowance. It also caps size at displayed liquidity and rounds down to whole lots. Unknown fees always block the order. The default broker and FX fee ceiling is USD 0.

Each order uses the most recent eligible quote held at assessment for simulation, or a fresh qualified streaming quote for IBKR. The latter uses prior close for its reference. Imported and IEX observations cannot authorize an IBKR order. The stored source revision, its ownership, the assessment evidence IDs and current publisher permission are rechecked before broker handoff. A newer finding blocks the earlier decision even if the newer model assessment is still pending. The execution ledger stores the headline digest and derived direction, so aging out publisher text does not destroy accounting history.

## Optional IBKR setup after independent operator review

The scheduler dispatches eligible orders in **Auto**. In **Recommend**, an authenticated owner can confirm one priced proposal through `POST /api/authority/confirm`. Both use the same submission service and IBKR adapter. Its tests use an in-memory Gateway double. The [TWS configuration guide](https://www.interactivebrokers.com/campus/trading-lessons/installing-configuring-tws-for-the-api/) explains session and port setup. The owner must independently verify the signed-in environment and exact managed account. A port, a displayed quote and read permission are each insufficient. The current adapter accepts a sole managed individual account with a DU-number for paper or a U-number for live, an approved dedicated nonzero API client ID and a USD allocation. Before submission it rejects ambiguous contracts, unrelated holdings and unexpected open orders. It caps purchases at the lower of settled USD cash and the available allocation. A mismatch between expected and reported cash during reconciliation blocks further submissions. Use an isolated allocation without manual trading or other API clients.

* Start with a separately authorized **paper** session only. Configure the encrypted saved IBKR account, enabled and read-authorized, in the intended environment. Keep the gateway reachable only on a trusted local connection. The app needs its own encrypted broker vault and a reviewed, writable TWS API session for actual submission. A disconnected deployment cannot submit. IBKR may require [periodic sign-in](https://www.interactivebrokers.com/docs/third-party-integrations/general-third-party-frequently-asked-questions).
* Verify an already entitled free [API streaming feed](https://www.interactivebrokers.com/docs/tws-api/doc/md/streaming-data) for the approved SMART contracts. No regulatory snapshot is requested. The adapter requires an explicit live-data callback, two valid sides, reported sizes, prior close, a known non-halted state and current US regular trading time. Observation starts at the local stream request. This is a conservative age bound on the new local subscription, without an exchange timestamp guarantee. Missing fields cause abstention.
* Verify an enforceable all-in maximum per order across applicable commissions and fees. A preview or [published estimate](https://www.interactivebrokers.ie/en/index.php?f=49808) cannot supply that guarantee. Leave the grant absent if the terms, entitlement or maximum cost are unknown. No payment, new subscription, data billing or overage is authorized by this setup.
* For a separately approved deployment, mount a private JSON file read-only, set `EVENT_BROKER_GRANTS_FILE` to its absolute in-app path, and enable the IBKR adapter only for that deployment. Keep `LIVE_TRADING_ENABLED=false` for paper. The following intentionally invalid, disabled example shows the field names. Replace placeholders privately. The local profile and saved-account APIs expose the internal owner and account UUIDs to their owner. Never commit the file or place it in a transfer bundle.

```json
{
  "user_id": "<owner UUID>",
  "account_id": "<saved account UUID>",
  "environment": "paper",
  "managed_account": "<exact managed account>",
  "host": "<exact saved host>",
  "port": 4002,
  "client_id": 17,
  "contract_ids": {"NVDA": 0},
  "write": false,
  "cancel": false,
  "free_api_smart_stream": false,
  "guaranteed_order_fee": null,
  "fee_basis": "contractual_all_in_ceiling",
  "guarantee_basis": "<verified agreement reference>",
  "expires_at": "<UTC timestamp>",
  "forward": null
}
```

The operator supplies exact positive qualified contract IDs, independent write and cancellation grants, validated data entitlement and the contractual fee maximum. There is one deployment grant at a time. Approval binds the saved account configuration and grant fingerprint. Any change requires review before further submissions. Select that account and environment in the UI and approve the mandate separately. The authenticated owner must authorize the actual paper test before a connected order. Keep the broker's own records and compare order, permanent and execution IDs, fills, commissions, cash and positions.

Live operation is a later owner decision outside this development Goal. It additionally requires a live deployment grant and independently enabled live setting, matching verified session, a forward record for this version, explicit acceptance of its results and limits, and a fresh live mandate. The forward object has `version` equal to `guidance-v1`, a positive observed `sessions` count, signed `net_return` in percent, nonnegative `costs` and `drawdown` in USD, and a 64-character lowercase `evidence_sha256` for the retained operator evidence. Results under 60 sessions display as insufficient. The app binds the owner's acceptance to the displayed figures, evidence digest and reviewed limits. A change to the forward record, limits, symbols, account or environment clears both approval checkboxes. Review the refreshed terms before checking them again. The operator verifies the underlying forward observations. No profit threshold, fixture, historic plan or test result can activate live trading.

## Halt, cancel and recover

Switch to Recommend, revoke the mandate or use the daily kill switch to fence new autonomous orders. The kill switch persists for the UTC day. A marked daily loss or drawdown breach also halts that mandate. A prior resting order can still fill during an outage. Do not assume revoking permission cancels it. Expiry or revocation also stops automated exits. A new mandate cannot inherit the prior holdings. Review outstanding orders, positions and cash against independent broker records and handle remaining exposure through the broker before replacing a mandate.

Use **Request cancellation** on the owned pending order. Cancellation requires a current independent cancel grant and an identified matching open order in the same account and client session. It remains pending until broker evidence resolves it. Revoking the trading mandate does not preclude separately authorized cancellation or reconciliation. If disconnected, use the broker's own controls and keep the receipts.

The database commits an intent, reservation and unique reference before the SDK write. A five-second handoff lease and the current mode, authority, evidence and quote expiry are checked again under lock. A lost acknowledgement blocks new orders. The worker rereads open and completed orders, [executions and commissions](https://www.interactivebrokers.com/docs/tws-api/doc/order-management/execution-details), holdings and USD balances. It deduplicates execution IDs and flags corrections, unknown commissions, mismatched limits, unexpected fills or balances for review. Sequential reads are not an atomic broker snapshot. The worker rechecks cancellations, rejections and expiry for late fills until 24 hours after the decision. Older gaps can exceed the gateway's available history. Leave trading disabled and reconcile with independent statements when IDs or receipts cannot be established. Never replay a write from a restored database. Preserve the journal and backups.

## Evidence and repeatable research

From the checkout run the scoped commands below. The marked fixture uses only synthetic data. Coverage from the full local check is reported separately.

```sh
scripts/local_check.sh tests/integration/{event_dispatch,event_ibkr,event_pipeline}_test.py tests/unit/{event_strategy,event_broker,event_replay}_test.py
poetry run python scripts/replay_events.py > .qa/event_replay.json
```

The scoped run at `2d3f103` passed 137 cases. They include two owners, competing workers, priced confirmation, simulated entry, exit and timer, grant removal between reservation and send, account and environment mismatch, zero or unknown cost, source revocation, lease expiry, lost acknowledgement, duplicate fills, cancellation and a late fill. Separate unchanged submission-journal and broker tests passed with the marked database and offline transport. These are engineering checks only.

A follow-up run of `scripts/local_check.sh tests/integration/event_ibkr_test.py tests/unit/event_broker_test.py` passed 84 cases, including a concurrent dispatch race, reused order ID, insufficient settled cash, revoked cancellation authority and disputed charges. The journal captures broker cash and allocated cash separately. Rechecking a cancellation after another authorized fill compares the current ledger against the broker balance, including cash outside the mandate. A missing allocation baseline requires review. A receipt that cannot be represented in the ledger remains in the journal and blocks trading.

After expanded denial coverage in `d770d6d`, the broker subset passed 101 cases. The additional tests in `996dbd4` check forward evidence independently of the live switch, including absent evidence, zero sessions and changes to either costs or the retained evidence digest. `scripts/local_check.sh browser` also exercises an isolated Chromium form with every request intercepted. It verifies that a changed evidence digest or limit clears consent and only the newly accepted forward hash is submitted. The browser test has no broker connection or account.

The [fixture plan](event-fixture-plan.json) was frozen in `95d56ac` before evaluation. The CLI produces 48 synthetic comparisons across two symbols, two chronological partitions, three market paths and four strategies. Each path starts with USD 1,000. NVDA and MSFT deliberately share the same synthetic prices and fixed assessment labels. They are not independent economic observations. No historical GGUF skill is inferred from these labels. Results below are per symbol on the three-session holdout. Net returns use closing bid marks. Costs include fees, half-spread and adverse slippage. Turnover is traded principal divided by starting capital.

| Path | Strategy | Net % | Drawdown % | Turnover | Fills | Unfilled | Costs USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| All | Cash | 0 | 0 | 0 | 0 | 0 | 0 |
| Flat | Buy and hold | −0.003 | 0.011 | 0.2 | 1 | 0 | 0.09 |
| Flat | Price only | 0 | 0 | 0 | 0 | 3 | 0 |
| Flat | News | −0.036 | 0.036 | 1.19994 | 6 | 0 | 0.60 |
| Falling | Buy and hold | −1.003 | 1.007 | 0.2 | 1 | 0 | 0.09 |
| Falling | Price only | 0 | 0 | 0 | 0 | 3 | 0 |
| Falling | News | −0.630 | 0.630 | 1.17 | 6 | 0 | 0.54 |
| Rally | Buy and hold | 0.997 | 0.011 | 0.2 | 1 | 0 | 0.09 |
| Rally | Price only | 0.595 | 0.013 | 0.20402 | 1 | 3 | 0.11 |
| Rally | News | 0.560 | 0.017965 | 1.22998 | 6 | 0 | 0.64 |

Each news path had three closed trades, zero false or missed fixture events and zero abstentions. The separate weekend regression tests Friday and Sunday advocacy, Monday's 13:55 Lisbon issuer announcement with three seconds of synthetic receipt lag, a syndicated copy, a 10% first-quote jump and a second issuer's denial. Earlier publication or board action grants no advance knowledge. Only a strictly later, eligible quote with sufficient displayed liquidity can fill an order. Non-USD observations are rejected because version one has no authorized FX route.

For a single permitted local path use `poetry run python scripts/replay_events.py --input /private/path.json`. Provide `symbol`, `model`, `strategy`, `slippage_bps`, `limits`, `revisions` and `quotes` using [the example generator](../../scripts/replay_events.py). Each revision needs its own ID, publication and receipt time, assessment time, source, headline, issuer, official status, model and outcome. Use `origin_id` for known copies and `expected_material` for labeled evaluation. Keep timestamps timezone-aware. Quote observations require bid and ask, sizes, currency, regular session, venue, feed, both timestamps, delay, halt status, reference and known fee. Preserve the frozen plan, model, input hash and output independently. **Economic evidence remains insufficient.**

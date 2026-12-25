# Operating the local event assistant

## Start with the simulator

1. Use [the local setup](../README.md#setup) for a new data-connected instance or [the offline bundle](OFFLINE.md) for a disconnected one. Existing installations need a tested backup, the matching vault keys and an upgrade to `0021_event_monitor`. See [recovery](acceptance/RUNBOOK.md). Run one app process and its scheduler. The GGUF and the database are local. Keep `LIVE_TRADING_ENABLED=false`, the broker grants path empty, external accounts disabled and signup closed for a private installation.
2. Sign in, open **Alerts** and confirm model readiness, source state and outbound permissions. Check **Monitor news in the background**, enter a watchlist and save. Holdings in practice accounts and the active allocation also qualify. Discovery adds other companies in the registry. Monitoring is per owner. The older read-only background scans have their own schedule.
3. Keep **Recommend** selected. Under **Trading authority**, expand **Review a standing mandate**. For a practice exercise choose **Local simulator**, NVDA, USD 1,000 allocation, 250 per order, 500 per position, 100 daily loss and 150 drawdown. Leave the fee ceiling at zero. Inspect the remaining limits and approve only this practice allocation. Review the saved terms under **Approved limits**.
4. Under **Import a private scenario**, use [the example JSON](../src/web/static/example-news.json). It is fictional and private. Times omitted from an import use local receipt for the simulation. Include timezone-aware publication and observation times for historical data. An old quote should show as stale. Check the headline, source, verification, time and **Evidence and uncertainty**. Confirmation in Recommend is a separate action on one priced, unexpired proposal.
5. For unattended practice, choose **Auto** and check the effective environment. Import a different fictional raised-guidance headline with a fresh quote, then a different cut-guidance headline with a fresh bid. Each revision is considered once. The model may abstain. Review the decision, cash, positions and order status. Returning to Auto cannot revive a previous proposal or failed order.

## Review aliases and evidence

The eight built-in issuers work without configuration. For additional reviewed names, set `EVENT_REGISTRY_FILE` to a local JSON file readable by the app process, then restart it. For example, this fictional entry adds one company and a dated role.

```json
[
  {
    "cik": "0000000001",
    "symbol": "FIX",
    "issuer": "Fixture Inc",
    "aliases": ["Fixture Corp"],
    "exchange": "NASDAQ",
    "currency": "USD",
    "roles": [{"name": "Synthetic Name", "start": "2025-01-01", "end": "2025-12-31"}]
  }
]
```

Each CIK must have ten digits. An entry for an existing CIK replaces its issuer details and aliases while retaining its ticker and historical roles. Role dates are inclusive. Ambiguous names, duplicate tickers across issuers, invalid intervals and files over 256 KiB are rejected. The registry permits discovery only. Source permission, watchlists and trading authority are separate. The optional macro channel covers selected central bank statements and rate decisions. These alerts have no issuer, position or trading decision.

EDGAR item metadata triggers a filing alert. The first matching item in this priority list sets the category. The headline keeps every recognized item.

| Priority | Item | Alert category |
|---|---|---|
| 1 | 1.03 | Bankruptcy or receivership |
| 2 | 4.02 | Earnings, non-reliance on financial statements |
| 3 | 2.02 | Earnings, results of operations |
| 4 | 5.02 | Leadership or compensation |
| 5 | 1.01 | Material agreement |
| 6 | 7.01 | Regulation FD disclosure |
| 7 | 8.01 | Other disclosure |

Amendments to these filings are corrections. Other item codes alone produce no alert. Read the underlying disclosure to determine what changed. A filing cannot establish a guidance signal.

The local assessment cites the primary revision and up to three related reports. It looks for a previous comparable issuer statement, contrary information and distinct reporting. Exact syndicated copies count once. Distinct outlets can still rely on a common source. Comparisons require explicit matching periods, metrics, currencies and units in two point forecasts. For example, two FY2027 revenue guidance figures in USD millions can be subtracted. An unlabeled amount or a range leaves the change unknown.

A measured pre-event midpoint requires a matching observation from the same feed, venue, currency and owner received during the 15 minutes before publication. A prior close or user-supplied reference has a separate meaning. Mixed, conditional, stale or conflicting guidance cannot qualify under `guidance-v2`. The previous version remains available for historical replay.

## Network choices and cost

| Choice | What to enable and how to verify it |
|---|---|
| Offline | Use the [isolated Compose deployment](OFFLINE.md) with `OFFLINE=true`. Login, stored news, chat, local imports, history, simulation and replay work without WAN. The setting suppresses external adapters. The separate network policy enforces isolation. |
| Public monitoring | In **Alerts**, select **Enable reviewed free sources** and save. This grants shared collection, even if personal monitoring is off. Check the last success, latest publication, gaps, next due time and UTC quota. See [source permissions and exact feed setup](SOURCES.md) for EDGAR, issuers, newsletters and optional IEX. An unavailable source is a gap in coverage. |
| Discord | Configure the owner’s private URL under **Discord delivery** only after reviewing [the payload and recovery rules](DISCORD.md). Send a test with explicit permission. Check the message ID, time and channel. No trading permission follows. |
| Brokers | Alpaca, Binance and Coinbase offer account reads only. IBKR supports separately granted paper and live paths. [Review the exact account, contracts, environment, fee guarantee, market data and forward evidence](acceptance/EVENT_EXECUTION.md) before approving any external mandate. The software checks these again at dispatch. A configured grant alone does not establish a working session. |

Service spend must remain €0. The assistant uses no hosted inference or paid data fallback. Leave billing-enabled, metered or uncertain providers off. Trading principal, electricity, hardware, bid/ask spread, broker charges and FX are separate. The first strategy uses USD cash and does no FX. The default order fee ceiling is USD 0. Unknown fees block execution. A price estimate does not establish a contractual maximum.

Bank sync is optional and disabled by default. It requires separate bank consent, a vault key, `BANK_SYNC_ENABLED`, independently verified `BANK_UNMETERED_ZERO_COST` and a positive `BANK_DAILY_REQUESTS` ceiling within verified limits. Each token, page and retry consumes the same persistent host allowance. HTTP 402 suspends the affected scheduled source or bank host across restarts. Stop that adapter and review the plan before any operator reset of its `source_budgets.next_request`. Never use the budget to justify a paid plan. The optional [MCP client](../config/mcp/setup.md) requires verified local TLS and a bound owner. It adds no broker authority.

## Stop, recover and review

- Select **Recommend** or **Revoke mandate** to stop new automated orders. **Halt auto-trading today** persists for the UTC day. A resting order can still fill during an outage. Revocation or expiry also stops automatic exits. A new mandate cannot inherit these positions. Review and manage any remaining broker exposure independently. For an authorized broker cancellation use **Request cancellation** and keep monitoring until the broker confirms. If permission or connectivity is lost, use the broker’s own controls. Check the gateway sign-in alert and compare execution IDs, fills, commissions, cash and holdings with independent broker records before resuming.
- Treat uncertain submissions as pending. Do not retry an order, clear its journal or replay writes from a backup. Reconnect, authenticate the exact account and let reconciliation run. Review any account mismatch or manual activity before a new mandate. A missing model still allows the factual alert. Inspect the queue, model-failure counter and observation age before trusting an assessment.
- When disk space is low, pause new ingestion, preserve the database and receipts, and free space using approved retention procedures. A failed database transaction leaves the revision queued. Resume once storage and the database are healthy. Check for feed gaps. Logs rotate. Cleanup targets quotes and resolved Discord deliveries older than 30 days. Pending and uncertain receipts remain for review. Findings and their alerts expire after 30 days or sooner if the source expires. Execution records remain for reconciliation. News text has separate [policy deadlines and cleanup](SOURCES.md). Review backups, report quotas and old exports separately.
- To reproduce the tests, measurements and known limits, use [local acceptance](acceptance/EVENT_VERIFICATION.md). For the selected always-on computer follow the [final-host procedure](acceptance/FINAL_HOST_HANDOFF.md), including the continuous 24-hour observation, a WAN-denied period and a new latency run. Carry forward [prospective evidence](acceptance/FORWARD_OBSERVATION.md) independently of the synthetic replay.

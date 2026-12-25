# Operating the household assistant

December 25, 2026 · Windows with WSL2 on this computer · database revision `0022_quote_expiry`

Start on loopback with [the offline stack](../OFFLINE.md). Use a different account for each person. Signup is closed by default. Keep the owner’s private settings, broker grants, key files, database volume and backups out of source control. For a populated database, preserve and rehearse a matching encrypted backup first. The disposable checks below cannot authorize or perform that migration.

## Controls

In **Alerts** choose symbols, factual monitoring, optionally the macro channel, research scans and weekly reports separately. Existing accounts keep their former effective scan and report preferences until first save. New alert subscriptions leave both off. The Lisbon preview uses the running scheduler, including its UTC weekly trigger, and the next eligible lease time. After downtime the next eligible tick reads current evidence. A missed scan never replays old orders.

Choose **Enable reviewed free sources** separately for connected collection. Read the status of each route. An independent general feed does not guarantee coverage of every symbol. No working source means a quiet screen says little. For an eligible headline check publication, first observation, saved fact, assessment and decision separately. The latest retrieval may be a 304. The source lag is measured when the newest published item changes. Earlier publication, upstream outages and provider cooldowns all precede local alert latency.

| Exact chat instruction | Local behavior |
|---|---|
| scan my watchlist now | Checks shared due leases, then shows the latest local alerts. A new fetch can still be processing. |
| explain this alert | Gives an explanation when unambiguous. Choose **Explain** on the desired card to identify one revision. |
| show my exposure | Shows the event allocation and earlier unresolved holdings. It is not a full broker statement. |
| show pending orders | Lists unresolved event orders visible to this account. |
| simulate this idea NVDA | Shows a hypothetical 24-hour comparison. The bare command asks which symbol. |
| halt my automation | Opens a separate authenticated action. Confirm it to block new automatic orders for today. Check resting orders independently. |

These short control replies are local to the active chat display. Use the event record and the authority screen for the durable history. Neither a chat reply nor an article grants authority. An order review names the account, environment, quantity, fee, limit, revision and expiry. The UI toggle alone cannot grant an autonomous allocation. Read [event authority and evidence](HOME_EVENT_SAFETY.md) before approving simulator testing.

## Outbound inventory

Offline requires both application checks and the isolated Compose overlay. The connected profile uses explicit grants. Keep the example's disabled integrations off until a zero-cost permission is documented. Ordinary chat, scheduling, reports and inference need no hosted model.

| Path | Permission and boundary |
|---|---|
| Public HTTPS, SEC and issuer feeds | A shared subscriber, active principal and current reviewed policy. SEC also needs identity and selected CIKs. Conditional requests share provider budgets. 402 suspends the host. 429 defers work. Chat and reports read permitted cached public news. Private news remains owner-scoped. |
| IEX quotes | One named owner, reviewed entitlement, explicit symbols and credentials. Regular exchange hours only. No SIP fallback. The observation alone never qualifies an external order. |
| Email | Optional private IMAP mailbox with matching owner, policy and sender filter. Rechecked in the worker and before each message. |
| Market and historical SDKs | Legacy Yahoo research gates default off. Keep them off for this home profile. They do not use the bounded public-feed downloader. |
| Bank and portfolio | Bank sync requires separate unmetered permission, keys and budget. Keep it off. Saved broker reads require owner scope. IBKR also needs the global switch. No general broker write tool is enabled. |
| Discord | Optional outbound webhook for permitted public messages only. The destination generation, current permission and delivery receipts govern edits. Uncertain delivery requires review. It cannot deliver while disconnected. |
| Broker execution | Separate configured gateway, external grant, authority, verified evidence, cost and reconciliation gates. No connected commissioning under this Goal. |
| MCP and house controller | Leave MCP off. Only expose the token-protected, read-only heartbeat to a trusted controller. Keep investment credentials and the rest of the UI away from IoT clients. Alarm on missed heartbeats from another device. |

Nginx admits at most 12 WebSockets per source address. One authenticated account has one admitted chat at a time, up to 12 requests per minute. At most eight owners can be admitted, two chat turns can progress and one native generation runs. New requests over capacity receive a retry interval. Factual alerts and the authenticated halt bypass native inference. The halt route has its own request budget.

**Household resources** reports the in-process budget for reviewed feeds, quote responses, mailbox retrieval and bank response bodies. At most two pulls run. The rolling minute ceiling is 37,500,000 bytes or 1% of the smaller measured throughput if lower. Set `MEASURED_WAN_MBPS` after measuring both directions. Reservations cover the maximum response before starting. If the configured cap is smaller than one reservation that request will be deferred. Counters restart with the app. LAN traffic, TLS overhead, uploader traffic, unrelated software, optional webhook and broker protocols are outside these counters. The nominal 1 Gbit/s subscription is not a measurement.

## Storage lifecycle

| Class | Action and limits |
|---|---|
| Quotes | After 30 days, delete up to 2,000 oldest rows every five minutes. Indexed and skip-locked. Maximum 576,000 removals per day versus 115,200 potential new observations. Backlog is shown up to 2,000+. A restart reselects remaining rows from PostgreSQL. |
| Findings and alerts | Hourly removal after 30 days or earlier policy expiry, up to 2,000 revisions per pass. A missing or expired revision cannot confer trading authority. |
| Discord receipts | Hourly, 30 days, 2,000 resolved rows per pass. Preserve pending and uncertain receipts, stripping old headline content. Never blindly resend. |
| News text | Policy deadlines apply immediately to search and display. Set `EXPIRE_PUBLIC_NEWS=true` to allow a five-minute public-only sweep, one source and up to 20 articles and 1,000 revisions per plan. It verifies the plan under lock and keeps IDs, hashes and clocks. Without opt-in, review `scripts/cleanup_news.py`. Private cleanup requires an explicit owner scope and preview. |
| Chat, reports and exports | Use the signed-in retention previews for inactive chat and report content. Inspect orphan PDFs and temporary files with the two `scripts/cleanup_report_*` utilities. Downloads are independent copies. A text expiry cannot erase a previously exported copy. |
| Logs and encrypted backups | Compose rotates three 10 MB files per service. Review `scripts/expire_database_backups.py` and `scripts/expire_recovery_bundles.py` using their preview and protected-copy counts. Keep at least one verified restore and matching keys before expiring any copy. |
| Accounting, orders and evidence | Preserve ledger, orders, outstanding reconciliation, audit hashes and agreements. The forward campaign has a 256 KiB cap and 60 scheduled sessions. Archive reviewed evidence independently. |

Check the last sweep, expired count, database size and application-volume free space weekly. Below `STORAGE_MINIMUM_FREE_BYTES` (default 1 GiB), or when storage cannot be read, discretionary background downloads pause. PDF writes reserve additional room. Check the Windows disk, Docker virtual disk and database volume separately. Deletion makes space reusable inside PostgreSQL and need not shrink the host file. Retained metadata, financial records and operator-managed copies still grow. When backlog persists or space is low, pause ingestion, resolve outstanding receipts, verify backups and review expiry previews. Never delete the database volume as a cleanup shortcut.

## Acceptance and restart

Run `scripts/local_check.sh` for the marked disposable suite and browser pass. The separate `household`, `latency` and `home-smoke` arguments exercise different tiers. The smoke run lasts 36 seconds plus startup and cleanup and has no model benchmark. See the [verification record](HOME_VERIFICATION.md) for results and the [checkpoint](../../HOME_GOAL_CHECKPOINT.md) for the frozen build location.

- **H1 pending.** Use [restricted LAN setup](../OFFLINE.md#restricted-home-lan). Confirm trusted clients and denied guest, ordinary IoT and IPv6 routes, actual forwarded identity, certificate trust, local DNS, no port forwards or public access, WAN loss and reconnect. Verify reboot startup without a developer shell, AC power and sleep, time continuity, thermal readings, Docker availability, free space and an encrypted isolated restore with matching keys. Run production ingress with a real household workload, measuring actual uplink, downlink and latency during a separately authorized window.
- **H2 pending.** Record permission, redistribution, retention, zero-cost terms, original URL and review expiry for each approved source. Use the owner's SEC identity and selected issuers. Check measured publication delay, gaps and recovery on authorized issuer and independent feeds. [Discord verification](../DISCORD.md) needs separate consent, a channel and a phone receipt. Never put a webhook URL in the report.
- **H3 pending.** Follow the [campaign procedure](HOME_EVENT_SAFETY.md#h3-campaign-remains-pending). Freeze the plan before recording. Review at 20 and 40 sessions and require 60 genuine qualifying exchange sessions. Record any insufficient sample as inconclusive.
- **H4 pending.** Check actual broker account, API rights, instrument qualification, cost guarantee and gateway recovery separately. Unknown or positive fees keep execution blocked. Paper lifecycle testing requires a separate owner decision. Live execution remains disabled.

Only after the owner has reserved an uninterrupted window, run `scripts/local_check.sh home-soak` on the frozen local build. The launcher creates a fresh marked PostgreSQL container and writes the boot identity, runner log, exit code and checkpoint below a unique ignored `.qa/home-observation.*` directory. Keep the machine awake, on power, with WSL and Docker running, and leave the source and model unchanged for 24 hours plus startup and cleanup. Ordinary light use is fine. No continuous internet access is required for this synthetic tier. Reboot, suspend, a clock jump, a failed restart or source changes can invalidate the window. Save partial evidence and start a fresh run after resolving the cause. See [the terminal review](FINAL_HOST_HANDOFF.md#independent-terminal-review-and-retention) before counting it.

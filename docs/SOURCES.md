# Source setup and rights record

## First start

With local authentication enabled, open **Alerts → Monitoring**, select **Enable reviewed free sources** and save. This approves the public starter profile below. Choose monitoring and your watchlist separately for personal alerts. Public articles are visible to other users of this installation. Each source is fetched once across accounts by a dedicated service identity with an unusable password and no monitoring preferences. The last active subscriber opting out stops this collection. `OFFLINE=true` suppresses external reads even if someone opted in. Local imports remain available.

The status panel and authenticated `GET /api/monitor` show the current receipt, next poll, gap flag, failure code and UTC-day request count for each starter source. A validation time means successful contact, including HTTP 304. Publication time is separate. An empty feed, missing overlap with the previous response or an item cap can hide an event. Inspect `gap` before relying on coverage. A new revision, its event work and the source checkpoint commit in one transaction. Host budgets are charged before the request even if the worker crashes.

## Reviewed public profile

Reviewed December 2026. The built-in grants expire at 00:00 UTC on 22 December 2027. Review changed terms sooner. Limits are local ceilings. No public feed key, billing account, paid snapshot or text retrieval from linked pages is required. The stored projection is headline, link, source, times and attributable metadata. The 30-day news window runs from first receipt. Expired items drop out of search and event processing. Use [the existing cleanup procedure](../scripts/cleanup_news.py) for physical text removal and account separately for exports, alerts and backups.

| Source and rights basis | Use, limitations and schedule |
|---|---|
| [Federal Reserve Board RSS](https://www.federalreserve.gov/feeds/feeds.htm) and [copyright notice](https://www.federalreserve.gov/disclaimer.htm) | The Board describes automated readers and allows reuse of Board information unless marked otherwise. Monitor [press releases](https://www.federalreserve.gov/feeds/press_all.xml) locally, credit the Board and allow its headline and link in owner alerts. Exclude graphics and third-party material. Every 10 minutes, at most 144 requests/day. |
| [Techdirt RSS](https://www.techdirt.com/feed/) and [publisher's reuse statement](https://www.techdirt.com/2011/03/28/sometimes-its-better-to-just-let-people-copy-your-content-than-deal-with-licensing/) | The publisher offers reader syndication and dedicates its own work to the public domain. Use original business and technology policy coverage for local analysis and owner headline/link alerts. Exclude bodies, embedded quotations, comments and linked publishers. Independent reporting has no issuer authority. Every 10 minutes, at most 144 requests/day. |
| [SEC EDGAR API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) and [fair access](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) | Free automated submissions data. Configure `SEC_ISSUERS='{"0001045810":"NVIDIA"}'` and `SEC_USER_AGENT` with a descriptive client name and real contact email separated by a space. Our application generates the factual headline from accession, form and item metadata and links the index. No filing text is redistributed. A 5.02 item can involve compensation. It cannot confirm a specific appointment. About 60 seconds per tracked CIK, 30,000/day shared, at least 500 ms between request starts across workers. |
| [NVIDIA releases](https://investor.nvidia.com/investor-resources/rss/default.aspx) and [terms §3](https://www.nvidia.com/en-eu/about-nvidia/terms-of-service/), [Intel RSS](https://www.intc.com/sitemap) and [terms](https://www.intel.com/content/www/us/en/legal/terms-of-use.html) | The catalog contains exact press-release feeds. Automated investment analysis and redistribution rights remain unconfirmed. Both stay blocked pending separate rights review. Synthetic issuer releases exercise both adapters offline. |
| [Alpaca Basic](https://docs.alpaca.markets/us/docs/about-market-data-api) and [feed differences](https://docs.alpaca.markets/us/docs/market-data-faq) | Optional. With existing zero-cost Basic credentials, verify private API use, non-display processing and 30-day storage permission first. Set `IEX_ZERO_COST_ENTITLED=true`, `IEX_OWNER_USER_ID`, `IEX_SYMBOLS='["NVDA"]'`, `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` locally. Only the opted-in owner receives data. One [latest quotes](https://docs.alpaca.markets/us/reference/stocklatestquotes-1) call for up to 20 symbols every 15 seconds, 5,760/day. Fixed IEX, no paid fallback. [Quote sizes](https://docs.alpaca.markets/us/docs/real-time-stock-pricing-data) are round lots. A missing halt flag or fee guarantee blocks execution. No quote redistribution. |

Legacy [NewsAPI](https://newsapi.org/pricing) and Guardian adapters have no production transport. A key cannot turn an uncertain plan into a free one. No social scraping, paywall bypass or GDELT publisher rights are assumed. Use an attributable permitted report for public advocacy. Private IMAP requires its own current mailbox-specific grant and active owner. Newsletter evidence cannot request Discord delivery.

## Optional Yahoo research

Leave `YAHOO_MARKET_DATA_ENABLED` and `YAHOO_HISTORICAL_DATA_ENABLED` off unless you have verified that the respective uncredentialed use is permitted, free and unmetered. Each setting is independent. The tools accept up to 20 symbols per batch. Chat, refreshes, portfolio enrichment and historical research share a process-local cap of 120 SDK operations per rolling minute and 4,000 per rolling day, charged before calls including failures. An SDK operation may involve multiple HTTP requests. These local limits reset on process restart and cannot enforce a provider billing quota. No credentials or paid fallback are supported here. Yahoo data cannot qualify an execution quote.

## Additional issuer configuration

Set `ISSUER_FEEDS` to a JSON object mapping an issuer name to a public HTTPS release feed. Use exact URLs without credentials, redirects or tokens. The existing NVIDIA and Intel catalog entries are `https://nvidianews.nvidia.com/cats/press_release.xml` and `https://www.intc.com/news-events/press-releases/rss`. Approval requires an exact `rss:` identity in `NEWS_SOURCE_POLICIES`. The following example is fictional. Substitute only independently verified permissions, article hosts, review dates and limits. Reduce cadence if terms require it. `allow_notification` requires separate headline and link sharing rights. The legacy hourly scheduler also requires an explicit `NEWS_SERVICE_USER_ID`. The legacy on-demand reader has its own process-local rate cap for fixed, unmetered RSS feeds. It shares that cap between chat and broad market refreshes. Only scheduled source counters survive restarts. Never configure a metered source in either profile.

```dotenv
ISSUER_FEEDS='{"Example":"https://issuer.invalid/releases.xml"}'
NEWS_SOURCE_POLICIES='{"rss:https://issuer.invalid/releases.xml":{"policy_id":"example-v1","permission_basis":"operator_reviewed_permission","terms_url":"https://issuer.invalid/terms","reviewed_at":"2026-12-22T00:00:00Z","review_due_at":"2027-01-22T00:00:00Z","article_hosts":["issuer.invalid"],"content_scope":"headline","retention_days":30,"zero_cost":true,"unattended":true,"allow_notification":false,"minimum_interval_seconds":60,"daily_budget":1440}}'
```

For offline testing, import [the private practice example](../src/web/static/example-news.json) or just the JSON object containing its `quote` property. Bid and ask sizes are shares for manual imports. An omitted observation time uses receipt time. Include the actual `observed_at` with timezone and `delay_seconds` for historical quotes. Manual imports cannot establish a broker entitlement.

## Validation

On 23 December 2026 the adapter and policy projection processed the following credential-free public HTTPS reads on the development host. Raw responses were discarded. The SHA-256 values fingerprint the received bytes before projection. All retained summary lengths were zero.

| Receipt UTC | Source | Status and items | SHA-256 |
|---|---|---|---|
| 18:09:05 | Federal Reserve | 200, 20 | `03d9767b44f826f3c4acda79854cba87ea297f564f4b44a51fd6948f7e4dadcd` |
| 18:09:06 | Techdirt | 200, 10 | `b7e7149d5a06c02146de497ba025e6101aa5c53f7d6f34fc4a6a29fb341a4ce6` |

The isolated suite below passed 194 tests on 23 December. It replays synthetic issuer, regulator, press, macro and quote inputs with no provider credentials. SEC online access awaits contact details and tracked issuers. IEX awaits the verified grant. Recheck all permitted feeds on the final host.

```sh
scripts/local_check.sh tests/integration/{collection_runtime,news*}_test.py tests/unit/{source_collection,news*,email_reader,public_fetch}_test.py
```

## First prospective shadow observation

On 24 December 2026 a single run of [the shadow observer](../scripts/shadow_observation.py) projected the public feeds through the production setup, polling, revision and factual-alert paths. The disposable observer used Recommend with discovery across the eight registered companies. It had no webhook, execution mandate, quote entitlement or model. The replay used the recorded first-availability times and the frozen `guidance-v1` simulator rules.

| Source | Revisions | Last successful check UTC | Most recent publication UTC | Requests | Gap |
|---|---:|---|---|---:|---|
| Federal Reserve | 20 | Dec 24 04:34:25 | Dec 21 21:00:00 | 1 | None detected |
| Techdirt | 10 | Dec 24 04:34:25 | Dec 24 03:39:00 | 1 | None detected |

All 30 records were retained for review. There were zero material alerts, candidate decisions, orders, fills or external notifications. Service cost was **€0**. There were zero quote sessions or closed trades. **Economic evidence remains insufficient.** This initial snapshot includes backfill. Neither publication lag on the first fetch nor the absence of a gap marker proves continuous coverage. The proposed 60-session observation and any brokerage work remain separate.

Capture and replay each use a fresh, marked PostgreSQL container. Capture makes one HTTPS read per approved feed and replaces only the previous local snapshot. It rejects a repeat during the first ten minutes. Replay runs with external socket connections denied. The script ignores the private application configuration, keeps a single headline-only trace in ignored `.qa/shadow.json`, and refuses replay after 30 days. Remove that local file after the retention window. Use the second command alone for offline verification.

```sh
scripts/local_check.sh shadow
OFFLINE=true scripts/local_check.sh shadow --replay
```

The independent offline replay matched all 30 revisions, alert identities and outcomes. The canonical snapshot SHA-256 was `49ea0c9311a359a5956a6aab32f0ff8dd637a433fb500585f240b12095b68e2e`. New observations will have different receipt times and identifiers.

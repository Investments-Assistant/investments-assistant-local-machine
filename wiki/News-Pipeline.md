# News pipeline

See [Source setup and rights record](../docs/SOURCES.md) for the enablement steps, terms, polling limits, evidence and pending permissions.

## Stored news

The starter scheduler picks due sources from [the exact catalog](../src/news/catalog.py). Each active source has a PostgreSQL lease and a host budget. A changed representation updates the article and appends an immutable revision and a durable event job in the same transaction. The first receipt remains attached to the article. The revision has its own availability timestamp. The event worker handles the most recent receipts first. The legacy hourly scheduler still needs a named active service user and reviewed policies.

IMAP operates on a separately configured mailbox and active owner. The scheduled job requests up to 50 messages without marking them read and uses a hashed mailbox and message identity. Newsletter revisions carry their owner's scope throughout processing and cannot create outbound alert requests.

## Search and scoring

The local `search_stored_news` tool uses PostgreSQL full-text search, the article GIN index and `plainto_tsquery`. Date, source and sentiment filters narrow the search. Results must pass owner visibility and current retention checks. Time-based research uses the revisions available at the requested instant, which can be much later than publication.

The on-demand `search_market_news` tool uses a smaller RSS subset and a maximum of 20 results. It retains up to 400 summary characters only where permitted and projects fields before matching the query. A disabled or failed source is reported separately from an empty result. This path makes no storage commitment and is unavailable offline.

Both paths use [shared feed parsing and vocabulary](../src/news/registry.py). The lexical scorer counts distinct positive and negative words. It supplies search metadata. Repeated copies count as one observation when grouping matching text. Materiality, verification and execution policy are separate decisions.

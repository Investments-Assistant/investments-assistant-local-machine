# Optional Discord delivery

1. Set a valid Fernet key in `BROKER_CREDENTIALS_KEY` and keep a protected copy outside the database. Preserve the existing key if credentials are already stored.
2. In a private Discord text channel you control, create an incoming webhook. Sign in locally and save its HTTPS URL in the notification settings. The destination accepts only `discord.com/api/webhooks/{id}/{token}` and the v10 equivalent. Treat the URL as a password. Never paste it into chat, shell history, screenshots or a support ticket.
3. With offline mode off, request a test notification. Verify the channel, the local delivery state, the acknowledgement timestamp and the Discord message ID. The test only queues the fixed test message. An acknowledgement establishes server receipt. Phone delivery depends on the device.
4. Disable the destination locally to clear the saved secret and cancel pending sends. If the URL leaked, delete the webhook in Discord too. Saving a replacement never reroutes previously queued alerts.

The optional webhook grants outbound notification permission only. The public alert pipeline supplies permitted headline, ticker, verification state, timestamps and link. Private newsletters, balances, account identifiers and order details stay local. The worker has no trading tools. Each owner’s encrypted destination is bound to the owner and configuration generation. Disabling external access pauses the worker.

[Discord webhook execution and edits](https://docs.discord.com/developers/resources/webhook) use server confirmation, suppress mentions and embeds and reuse an acknowledged message for subsequent revisions. [Discord rate limits](https://docs.discord.com/developers/topics/rate-limits) control cooldowns. Local ceilings are 500 attempts per owner per UTC day, five sends per worker tick, a four-second request deadline and three attempts on explicit throttling. Expired alerts over 15 minutes old coalesce into a dated summary. Review details in local history. Delivery records have a 30-day retention window.

A timeout, missing acknowledgement or interrupted attempt leaves an `uncertain` record. Check the channel before requesting another test. The worker never automatically retries an ambiguous attempt. A revoked destination or inaccessible vault requires local reconfiguration. The default destination is disabled. Local tests use an injected HTTP transport and provide no proof of actual Discord delivery.

Run `scripts/local_check.sh tests/unit/discord_test.py tests/integration/discord_delivery_test.py` with the staged PostgreSQL image.

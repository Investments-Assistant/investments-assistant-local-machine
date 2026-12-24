# Optional local MCP bridge

The application runs without MCP. For a trusted local stdio client, install the locked optional dependency with `poetry install -E mcp`. Keep the tool results on this computer. Connecting a hosted client can disclose private account data and incur charges.

1. Choose one active local account. Set `MCP_ENABLED=true`, its `MCP_USER_ID` and a new high-entropy `MCP_AUTH_TOKEN` on the server. Keep that secret outside the repository.
2. On the client, supply the matching token through the environment and point `MCP_CA_FILE` at a verified PEM trust file. The certificate must cover the selected IP address.
3. Run `poetry run python scripts/mcp_server.py` from the checkout. The default origin is `https://127.0.0.1:8443`. In online mode an explicit private IP HTTPS origin is also supported through `--base-url`. Set `OFFLINE=true` on both processes for loopback only. TLS checks remain mandatory and proxy environment settings are ignored.
4. Requests go through the normal owner-bound tool dispatcher. The bridge cannot grant a mandate or confirm, cancel or transmit an IBKR order. To revoke access, disable MCP and rotate the token.

The desktop bridge is optional. Its local boundary tests do not constitute an external client or broker receipt.

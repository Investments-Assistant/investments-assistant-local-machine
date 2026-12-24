#!/usr/bin/env python3
"""Optional stdio bridge to the authenticated local tools endpoint. See config/mcp/setup.md."""

from __future__ import annotations

import os
import ssl
import sys
import json
import asyncio
from pathlib import Path
import argparse
import ipaddress

import httpx

# ---------------------------------------------------------------------------
# Resolve project root so we can import tool definitions without installing
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT))

from src.tools.definitions import TOOL_DEFINITIONS  # noqa: E402


def _to_mcp_tools(definitions: list[dict]) -> list:
    """Convert internal tool definitions to mcp.types.Tool objects."""
    from mcp import types

    return [
        types.Tool(
            name=t["name"],
            description=t["description"],
            inputSchema=t["input_schema"],
        )
        for t in definitions
    ]


async def _call_tool(base_url: str, tool_name: str, arguments: dict, verify_ssl: bool, auth_token: str) -> str:
    """Never forward the bearer token through proxies, redirects or an unverified origin."""
    from src import config

    url = httpx.URL(base_url)
    try:
        address = ipaddress.ip_address(url.host)
    except ValueError:
        raise ValueError("Use a loopback or private network IP literal") from None
    local = address.is_loopback
    private = any(
        address in ipaddress.ip_network(cidr) for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
    )
    if not local and (config.settings.offline or not private):
        raise ValueError("MCP destination unavailable")
    if (
        url.scheme != "https"
        or not verify_ssl
        or not auth_token
        or url.userinfo
        or url.path != "/"
        or url.query
        or url.fragment
    ):
        raise ValueError("Use a verified HTTPS origin and configured token")
    context = ssl.create_default_context(cafile=os.environ.get("MCP_CA_FILE") or None)
    async with httpx.AsyncClient(verify=context, timeout=60.0, trust_env=False, follow_redirects=False) as client:
        headers = {"Authorization": f"Bearer {auth_token}"} if auth_token else {}
        response = await client.post(
            url.copy_with(path="/api/tools/invoke"),
            json={"tool_name": tool_name, "tool_input": arguments},
            headers=headers,
        )
        response.raise_for_status()
        payload = response.json()
        return payload.get("result", json.dumps(payload))


def build_server(base_url: str, verify_ssl: bool, auth_token: str):
    from mcp import types
    from mcp.server import Server

    server = Server("investment-assistant")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return _to_mcp_tools(TOOL_DEFINITIONS)

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> list[types.TextContent]:
        try:
            result = await _call_tool(base_url, name, arguments, verify_ssl, auth_token)
        except httpx.HTTPStatusError as exc:
            result = json.dumps(
                {
                    "error": f"HTTP {exc.response.status_code}",
                    "detail": exc.response.text,
                }
            )
        except Exception as exc:
            result = json.dumps({"error": str(exc)})
        return [types.TextContent(type="text", text=result)]

    return server


async def main(base_url: str, verify_ssl: bool, auth_token: str) -> None:
    from mcp.server.stdio import stdio_server

    server = build_server(base_url, verify_ssl, auth_token)

    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Investment Assistant MCP Server")
    parser.add_argument(
        "--base-url",
        default="https://127.0.0.1:8443",
        help="Verified local HTTPS origin",
    )
    parser.add_argument(
        "--no-verify-ssl",
        action="store_true",
        help="Unsupported. Use MCP_CA_FILE to trust the local certificate",
    )
    parser.add_argument(
        "--auth-token",
        default=os.environ.get("MCP_AUTH_TOKEN", ""),
        help="Bearer token configured as MCP_AUTH_TOKEN on the local server",
    )
    args = parser.parse_args()

    verify_ssl = not args.no_verify_ssl
    if not verify_ssl:
        parser.error("Use MCP_CA_FILE to trust the server certificate")
    if not args.auth_token:
        parser.error("--auth-token or MCP_AUTH_TOKEN is required")
    asyncio.run(main(args.base_url, verify_ssl, args.auth_token))

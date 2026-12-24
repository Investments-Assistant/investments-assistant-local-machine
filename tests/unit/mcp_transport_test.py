"""The optional stdio client never needs to send a credential beyond the selected local server."""

from unittest.mock import patch

import httpx
import pytest

from scripts.mcp_server import _call_tool


@pytest.mark.parametrize(
    "origin,verify,offline",
    [
        ("https://10.8.0.1", True, True),
        ("https://8.8.8.8", True, False),
        ("https://example.invalid", True, False),
        ("https://user@127.0.0.1", True, False),
        ("https://127.0.0.1/path", True, True),
        ("http://127.0.0.1", True, True),
        ("https://127.0.0.1", False, True),
    ],
)
async def test_invalid_origin_rejected_before_client(force_development_env, origin, verify, offline):
    force_development_env.offline = offline
    with patch("scripts.mcp_server.httpx.AsyncClient") as transport, pytest.raises(ValueError):
        await _call_tool(origin, "tool", {}, verify, "fixture")
    transport.assert_not_called()


async def test_loopback_no_proxy_or_redirects(force_development_env):
    force_development_env.offline = True
    origin = "https://127.0.0.1:8443"
    with patch("scripts.mcp_server.httpx.AsyncClient") as transport:
        post = transport.return_value.__aenter__.return_value.post
        post.return_value = httpx.Response(200, json={"result": "OK"}, request=httpx.Request("POST", origin))
        assert await _call_tool(origin, "tool", {}, True, "fixture") == "OK"
        assert not transport.call_args.kwargs["trust_env"]
        assert not transport.call_args.kwargs["follow_redirects"]
        assert str(post.call_args.args[0]) == origin + "/api/tools/invoke"

import httpx
import pytest

from src.events import discord


@pytest.mark.parametrize(
    "url",
    [
        "http://discord.com/api/webhooks/123456789012345678/",
        "https://user@discord.com/api/webhooks/123456789012345678/",
        "https://discord.com.example.org/api/webhooks/123456789012345678/",
        "https://discord.com/api/webhooks/123456789012345678/%2f",
        "https://discord.com/api/webhooks/123456789012345678/../",
        "https://discord.com/api/webhooks/123456789012345678/?",
        "https://discord.com/api/webhooks/123456789012345678/#",
    ],
)
def test_strict_hook_path(url):
    with pytest.raises(ValueError, match="^INVALID_DISCORD_WEBHOOK$"):
        discord._validate(url + "a" * 50)


def test_cooldown_headers():
    assert discord._cooldown(httpx.Response(429, headers={"Retry-After": "120"}), {"retry_after": 25}) == 120
    assert discord._cooldown(httpx.Response(429), {}) == 60
    assert (
        discord._cooldown(
            httpx.Response(200, headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset-After": "5.25"}), {}
        )
        == 5.25
    )

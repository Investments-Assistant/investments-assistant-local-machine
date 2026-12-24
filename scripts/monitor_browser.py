"""Shared browser acceptance steps for fresh synthetic, disposable users only."""

import json
from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect


def configure(page):
    if not page.locator("#monitor-view").is_visible():
        page.locator("#monitor-tab").click()
    expect(page.locator("#monitor-registry")).to_contain_text("NVDA")
    page.locator("#monitor-enabled").check()
    page.locator("#monitor-symbols").fill("NVDA")
    page.locator("#monitor-save").click()
    expect(page.locator("#monitor-feedback")).to_have_text("Monitoring saved.")
    expect(page.locator("#monitor-health")).to_contain_text("Monitoring on")
    page.locator("#authority-setup summary").click()
    expect(page.locator("#authority-environment")).to_have_value("simulator")
    page.locator("#authority-symbols").fill("NVDA")
    for field, value in dict(capital=1000, max_order=250, max_position=500, daily_loss=100, drawdown=150).items():
        page.locator("#limit-" + field).fill(str(value))
    page.locator("#authority-approved").check()
    assert page.locator("#authority-form").evaluate("form => form.checkValidity()")
    page.locator("#authority-approve").click()
    expect(page.locator("#monitor-feedback")).to_have_text("Mandate approved.")
    expect(page.locator("#authority-effective")).to_contain_text("simulator")
    expect(page.locator("#authority-terms")).to_contain_text("guidance-v1")
    expect(page.locator("#authority-terms")).to_contain_text("Fee ceiling ($) 0")


def upload(page, headline=None, **price):
    quote = dict(symbol="NVDA", bid="99.95", ask="100", bid_size=50, ask_size=50, reference="100", fee="0") | price
    payload = {"quote": quote}
    if headline:
        payload.update(headline=headline, issuer="NVIDIA", source="Fictional practice release", official=True)
    if not page.locator("#monitor-import").evaluate("e => e.open"):
        page.locator("#monitor-import summary").click()
    page.locator("#monitor-file").set_input_files(
        {"name": "event.json", "mimeType": "application/json", "buffer": json.dumps(payload).encode()}
    )
    with page.expect_response("**/api/monitor/import") as response:
        page.locator("#monitor-load").click()
    assert response.value.ok, response.value.status
    if headline:
        revision = response.value.json()["revision_id"]
        card = page.locator(f'[data-revision="{revision}"]')
        expect(card).to_contain_text(headline, timeout=10000)
        expect(card).to_contain_text("Inference", timeout=60000)
        return card


def offline_flow(page, base, restarted):
    """Run through the deployed browser on first start and a real process restart."""
    expect(page).to_have_title("Investment Assistant")
    page.locator("#monitor-tab").click()
    expect(page.locator("#monitor-health")).to_contain_text("Offline")
    expect(page.locator("#monitor-health")).to_contain_text("Local model ready")
    if restarted:
        expect(page.locator("#monitor-events")).to_contain_text("NVIDIA raises guidance for Q4")
        expect(page.locator("#monitor-quote")).to_contain_text("Stale")
        expect(page.locator("#authority-balance")).to_contain_text("2 NVDA")
    else:
        configure(page)
        page.locator("#btn-auto").click()
    expect(page.locator("#authority-effective")).to_contain_text("Auto · simulator")
    headline = "NVIDIA cuts guidance for Q4" if restarted else "NVIDIA raises guidance for Q4"
    card = upload(page, headline)
    expect(card).to_contain_text("Fictional practice release")
    expect(card).to_contain_text("filled", timeout=30000)
    expect(page.locator("#authority-orders")).to_contain_text("sell 2 NVDA" if restarted else "buy 2 NVDA")
    result = page.context.request.get(base + "/api/authority").json()
    assert result["environment"] == "simulator" and len(result["orders"]) == (2 if restarted else 1)
    assert result["positions"] == ({} if restarted else {"NVDA": "2"})
    upload(page, observed_at=(datetime.now(UTC) - timedelta(days=3)).isoformat())
    expect(page.locator("#monitor-quote")).to_contain_text("Stale")
    return dict(orders=len(result["orders"]), cash=result["cash"], positions=result["positions"], stale=True)


def verify_monitor(page, context, other, base, screenshots):
    page.locator("#chat-retention-controls").evaluate("e => e.open = false")
    configure(page)
    card = upload(page, "NVIDIA raises guidance for Q1")
    expect(card).to_contain_text("RECOMMEND", timeout=10000)
    expect(card).to_contain_text("ms after receipt")
    assert context.request.get(base + "/api/authority").json()["orders"] == []
    expect(page.locator("#authority-confirm")).to_contain_text("Confirm buy 2 NVDA")
    assert other.request.get(base + "/api/monitor/feed").json() == []
    assert context.request.post(base + "/api/monitor/settings", data={}).status == 403
    card.get_by_role("button", name="Acknowledge").click()
    expect(card).to_contain_text("acknowledged")
    page.set_viewport_size({"width": 1440, "height": 1000})
    if "hidden" in (page.locator("#sidebar").get_attribute("class") or ""):
        page.locator("#sidebar-toggle").click()
    page.locator("#btn-auto").click()
    expect(page.locator("#authority-effective")).to_contain_text("Auto · simulator")
    for i, fee in enumerate([None, "1"]):
        denied = upload(page, f"NVIDIA raises guidance in scenario {i}", fee=fee)
        expect(denied).to_contain_text("UNKNOWN_OR_EXCESS_COST", timeout=10000)
    assert context.request.get(base + "/api/authority").json()["orders"] == []
    for headline, action in (("NVIDIA raises guidance for Q2", "buy"), ("NVIDIA cuts guidance for Q3", "sell")):
        expect(upload(page, headline)).to_contain_text("filled", timeout=10000)
        expect(page.locator("#authority-orders")).to_contain_text(action + " 2 NVDA")
    result = context.request.get(base + "/api/authority").json()
    assert result["cash"] == "999.90" and not result["positions"]
    assert [row["side"] for row in result["orders"]] == ["sell", "buy"]
    assert not other.request.get(base + "/api/authority").json()["orders"]
    page.locator("#monitor-view").evaluate("e=>e.scrollTop=0")
    page.screenshot(path=str(screenshots / "monitor-desktop.png"))
    page.locator("#authority-revoke").click()
    expect(page.locator("#authority-effective")).to_contain_text("APPROVED_MANDATE_REQUIRED")
    expect(upload(page, "NVIDIA raises guidance for Q4")).to_contain_text("APPROVED_MANDATE_REQUIRED", timeout=10000)
    assert len(context.request.get(base + "/api/authority").json()["orders"]) == 2
    # A new allocation must never revive the earlier denied order.
    configure(page)
    expect(page.locator("#authority-effective")).to_contain_text("Eligible for checks")
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator(".kill-switch").click()
    expect(page.locator("#authority-effective")).to_contain_text("DAILY_HALT")
    blocked = upload(page, "NVIDIA raises guidance for Q1 next year")
    expect(blocked).to_contain_text("DAILY_HALT", timeout=10000)
    assert context.request.get(base + "/api/authority").json()["orders"] == []
    page.locator("#btn-recommend").click()
    expect(page.locator("#authority-effective")).to_contain_text("Recommend")
    page.locator("#monitor-view").evaluate("e=>e.scrollTop=0")

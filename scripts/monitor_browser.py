"""Shared browser acceptance steps for fresh synthetic, disposable users only."""

import json
from pathlib import Path
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from playwright.sync_api import expect


def fill_limits(page):
    page.locator("#authority-symbols").fill("NVDA")
    for field, value in dict(capital=1000, max_order=250, max_position=500, daily_loss=100, drawdown=150).items():
        page.locator("#limit-" + field).fill(str(value))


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
    fill_limits(page)
    page.locator("#authority-approved").check()
    assert page.locator("#authority-form").evaluate("form => form.checkValidity()")
    page.locator("#authority-approve").click()
    expect(page.locator("#monitor-feedback")).to_have_text("Mandate approved.")
    expect(page.locator("#authority-effective")).to_contain_text("simulator")
    expect(page.locator("#authority-terms")).to_contain_text("guidance-v2")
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
    if restarted:
        # Keep the original contradictory release as a negative control before testing an independent exit.
        contrary = upload(page, "NVIDIA cuts guidance for Q4")
        expect(contrary).to_contain_text("INSUFFICIENT_OR_CONFLICTING_EVIDENCE")
        expect(contrary).to_contain_text("NO_QUALIFYING_GUIDANCE")
        assert page.context.request.get(base + "/api/authority").json()["positions"] == {"NVDA": "2"}
    headline = "NVIDIA cuts guidance for Q1" if restarted else "NVIDIA raises guidance for Q4"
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


def verify_forward_review(browser):
    """Render the real form in an isolated browser. Every HTTP request ends at a local fixture."""
    from src.execution.policy import digest

    static = Path(__file__).resolve().parents[1] / "src/web/static"
    forward = dict(
        status="observed",
        version="guidance-v2",
        sessions=61,
        net_return="-0.4",
        costs="1",
        drawdown="15",
        evidence_sha256="a" * 64,
    )
    receipt = dict(state="delivered", message_id="fixture-734", acknowledged_at="2026-03-16T13:55:00Z")
    submissions = []

    def fixture(route):
        path = urlsplit(route.request.url).path
        if path == "/":
            route.fulfill(path=static / "index.html")
        elif path == "/static/monitor.js":
            route.fulfill(path=static / "monitor.js")
        elif path == "/static/app.js":
            route.fulfill(
                content_type="application/javascript",
                body="const csrfToken=()=>null, brokerAccounts=[{broker:'ibkr',id:'fixture',display_name:'Fixture'}]",
            )
        elif path in ("/api/authority", "/api/authority/approve"):
            if path.endswith("/approve"):
                submissions.append(route.request.post_data_json)
            route.fulfill(json=dict(positions={}, orders=[], forward=forward, forward_hash=digest(forward)))
        elif path == "/api/monitor":
            route.fulfill(
                json=dict(
                    offline=True,
                    symbols=[],
                    registry=[],
                    collection=dict(sources=[]),
                    model={},
                    discord=dict(test_receipt=receipt),
                )
            )
        else:
            route.fulfill(status=204)

    context = browser.new_context(service_workers="block")
    try:
        context.route("**/*", fixture)
        page = context.new_page()
        page.goto("http://127.0.0.1/")
        page.locator("#monitor-view").evaluate("panel => panel.hidden = false")
        page.locator("#authority-setup summary").click()
        page.locator("#authority-environment").select_option("live")
        page.locator("#authority-account").select_option("fixture")
        fill_limits(page)
        report = page.locator("#authority-forward")
        expect(report).to_contain_text("return -0.4% · costs 1 USD · drawdown 15 USD")
        expect(report).to_contain_text(forward["evidence_sha256"])
        accept, approve = page.locator("#authority-accept"), page.locator("#authority-approved")
        accept.check()
        approve.check()
        page.evaluate("refreshAuthority()")
        expect(accept).to_be_checked()
        expect(approve).to_be_checked()
        # Even identical numbers with a different source record need fresh acceptance.
        old_hash = digest(forward)
        forward["evidence_sha256"] = "b" * 64
        page.evaluate("refreshAuthority()")
        expect(report).to_contain_text(forward["evidence_sha256"])
        expect(accept).not_to_be_checked()
        expect(approve).not_to_be_checked()
        accept.check()
        approve.check()
        page.locator("#limit-max_order").fill("200")
        expect(accept).not_to_be_checked()
        expect(approve).not_to_be_checked()
        page.locator("#authority-approve").click()
        assert not submissions
        accept.check()
        approve.check()
        page.locator("#authority-approve").click()
        expect(page.locator("#monitor-feedback")).to_have_text("Mandate approved.")
        assert len(submissions) == 1
        body = submissions[0]
        assert body["account_id"] == "fixture" and body["accept_forward"] and body["max_order"] == "200"
        assert body["forward_hash"] == digest(forward) != old_hash
        page.evaluate("refreshMonitor()")
        status = page.locator("#discord-status")
        expect(status).to_contain_text("Latest test · delivered · Receipt fixture-734")
        expect(status).to_contain_text(
            page.evaluate("stamp => new Date(stamp).toLocaleString()", receipt["acknowledged_at"])
        )
        receipt = None
        page.evaluate("refreshMonitor()")
        expect(status).not_to_contain_text("Latest test")
    finally:
        context.close()


def verify_monitor(page, context, other, base, screenshots):
    verify_forward_review(context.browser)
    page.locator("#chat-retention-controls").evaluate("e => e.open = false")
    configure(page)
    expect(page.locator("#authority-effective")).to_contain_text("Manual confirmation")
    card = upload(page, "NVIDIA raises guidance for Q1")
    expect(card).to_contain_text("RECOMMEND", timeout=10000)
    expect(card).to_contain_text("ms after receipt")
    assert context.request.get(base + "/api/authority").json()["orders"] == []
    expect(page.locator("#authority-confirm")).to_contain_text("Confirm buy 2 NVDA")
    assert other.request.get(base + "/api/monitor/feed").json() == []
    assert context.request.post(base + "/api/monitor/settings", data={}).status == 403
    expect(page.locator("#authority-proposal")).to_contain_text("Evidence")
    expect(page.locator("#monitor-coverage")).to_contain_text("NVDA")
    assert not page.locator("#monitor-reports").is_checked()
    assert not page.locator("#monitor-scans").is_checked()
    page.locator("#shadow-preview summary").click()
    page.locator("#shadow-symbol").fill("NVDA")
    page.locator("#shadow-run").click()
    expect(page.locator("#shadow-result")).to_contain_text("Hypothetical")
    page.locator("#shadow-preview summary").click()
    card.get_by_role("button", name="Explain", exact=True).click()
    expect(page.locator(".msg.assistant").last).to_contain_text("Fictional practice release")
    page.locator("#monitor-tab").click()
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
    expect(page.locator("#authority-effective")).to_contain_text("Alerts only")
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

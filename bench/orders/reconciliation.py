"""Verify the local Angular reconciliation console with real PostgreSQL fixtures."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

from playwright.async_api import Error, async_playwright, expect


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--project", default="wgrecon")
parser.add_argument("--channel")
args = parser.parse_args()
BASE = "http://127.0.0.1:18090"
ENDPOINT = BASE + "/api/reconciliation/orders"
COMPOSE = ["docker", "compose", "-p", args.project, "-f", "docker-compose.yml",
           "-f", "compose.orders.yml", "-f", "compose.reconciliation.yml"]


def seed(prefix):
    """Insert synthetic rows in one transaction into the dedicated test database."""
    sql = """
        BEGIN;
        INSERT INTO purchase_orders (order_id, amount_minor, currency)
        SELECT :'prefix' || '-' || suffix, 725, 'USD'
          FROM (VALUES ('queued'), ('published'), ('received'), ('mismatch')) AS names(suffix);
        INSERT INTO orders_outbox (order_id, published_at) VALUES
            (:'prefix' || '-queued', NULL), (:'prefix' || '-published', now()),
            (:'prefix' || '-received', now()), (:'prefix' || '-mismatch', now());
        INSERT INTO orders_inbox (order_id) VALUES (:'prefix' || '-received'), (:'prefix' || '-mismatch');
        INSERT INTO charges (charge_id, state, amount_minor, currency, last_event_id)
        SELECT order_id, 'captured', 725, 'USD', order_id || '-seed'
          FROM purchase_orders WHERE order_id IN (:'prefix' || '-published', :'prefix' || '-received',
                                                    :'prefix' || '-mismatch');
        INSERT INTO ledger_entries (charge_id, entry_type, amount_minor, currency, source_event_id)
        VALUES
            (:'prefix' || '-published', 'captured', 725, 'USD', :'prefix' || '-event1'),
            (:'prefix' || '-received', 'authorized', 725, 'USD', :'prefix' || '-event2'),
            (:'prefix' || '-received', 'captured', 725, 'USD', :'prefix' || '-event3'),
            (:'prefix' || '-mismatch', 'captured', 725, 'EUR', :'prefix' || '-event4'),
            (:'prefix' || '-mismatch', 'captured', 999, 'USD', :'prefix' || '-event5');
        INSERT INTO purchase_orders (order_id, amount_minor, currency)
        SELECT :'prefix' || '-bulk-' || lpad(number::text, 2, '0'), 725, 'USD'
          FROM generate_series(1, 52) AS number;
        INSERT INTO orders_outbox (order_id, published_at)
        SELECT order_id, now() FROM purchase_orders
         WHERE left(order_id, length(:'prefix') + 6) = :'prefix' || '-bulk-';
        COMMIT;
    """
    subprocess.run(COMPOSE + ["exec", "-T", "postgres", "sh", "-ec",
                              'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v "prefix=$1"',
                              "psql", prefix], input=sql, text=True, check=True,
                   stdout=subprocess.DEVNULL, timeout=30)


async def readiness(request):
    for _ in range(60):
        try:
            if (await request.get(ENDPOINT, timeout=1000)).ok:
                return
        except Error:
            pass
        await asyncio.sleep(0.5)
    raise RuntimeError("Spring Boot reconciliation API did not become ready")


async def delayed_response(page, order_field, old_id, fresh_id, older_error=False):
    waited, release, handled = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def delay_old(route):
        request = route.request
        if parse_qs(urlparse(request.url).query).get("orderId") != [old_id]:
            await route.continue_()
            return
        response = await route.fetch()
        assert response.ok and (await response.json())["items"][0]["id"] == old_id
        waited.set()
        await release.wait()
        try:
            if older_error:
                await route.fulfill(status=503, json={"error": "Delayed fixture"})
            else:
                await route.fulfill(response=response)
        except Error as error:
            # Chromium can dispose the intercepted request after Angular aborts it.
            if "Target page" in str(error):
                raise
        finally:
            handled.set()

    await page.route("**/api/reconciliation/orders?*", delay_old)
    try:
        await order_field.fill(old_id)
        await asyncio.wait_for(waited.wait(), timeout=8)
        await expect(page.get_by_role("status")).to_have_text("Loading orders…")
        await order_field.fill(fresh_id)
        await expect(page.get_by_role("rowheader", name=fresh_id, exact=True)).to_be_visible()
        release.set()
        await asyncio.wait_for(handled.wait(), timeout=8)
        await page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
        await expect(page.get_by_role("rowheader", name=fresh_id, exact=True)).to_be_visible()
        await expect(page.get_by_role("rowheader", name=old_id, exact=True)).to_have_count(0)
        await expect(page.get_by_role("alert")).to_have_count(0)
    finally:
        release.set()
        await page.unroute("**/api/reconciliation/orders?*", delay_old)


async def test(browser, axe):
    async with await browser.new_context(viewport={"width": 390, "height": 844}) as context:
        await readiness(context.request)
        prefix = "recon" + uuid4().hex[:12]
        seed(prefix)
        queued, published, received, mismatch = [f"{prefix}-{name}" for name in ("queued", "published", "received", "mismatch")]
        response = await context.request.get(ENDPOINT, params={"orderId": mismatch, "ledger": "missing"})
        assert response.ok and (await response.json())["items"][0]["ledgerMatches"] == 0
        response = await context.request.get(ENDPOINT, params={"delivery": "unknown"})
        assert response.status == 400
        response = await context.request.post(ENDPOINT, data={})
        assert response.status == 404
        response = await context.request.get(ENDPOINT, params={"afterId": prefix + "-bulk-"})
        first = await response.json()
        assert len(first["items"]) == 50 and first["nextAfterId"] == prefix + "-bulk-50"
        response = await context.request.get(ENDPOINT, params={"afterId": first["nextAfterId"]})
        assert [row["id"] for row in (await response.json())["items"][:2]] == [prefix+"-bulk-51", prefix+"-bulk-52"]

        page = await context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.goto(BASE)
        await expect(page.get_by_role("heading", name="Order reconciliation")).to_be_visible()
        await page.keyboard.press("Tab")
        await expect(page.get_by_role("link", name="Skip to results")).to_be_focused()
        await page.keyboard.press("Enter")
        await expect(page.get_by_role("heading", name="Orders", exact=True)).to_be_focused()

        order_field = page.get_by_label("Order ID", exact=True)
        delivery = page.locator("#delivery")
        ledger = page.locator("#ledger")
        await order_field.focus()
        await page.keyboard.type(queued)
        await expect(page.get_by_role("rowheader", name=queued, exact=True)).to_be_visible()
        await page.keyboard.press("Tab")
        await expect(delivery).to_be_focused()
        await page.keyboard.press("End")
        await expect(delivery).to_have_value("received")
        await expect(page.get_by_text("No orders match these filters.")).to_be_visible()
        await order_field.fill(received)
        row = page.get_by_role("row").filter(has_text=received)
        await expect(row.get_by_text("Multiple matches", exact=True)).to_be_visible()
        await ledger.select_option("matched")
        await expect(page.get_by_text("No orders match these filters.")).to_be_visible()
        await page.get_by_role("button", name="Clear filters").click()
        await expect(order_field).to_have_value("")
        await expect(delivery).to_have_value("")
        await expect(ledger).to_have_value("")
        await order_field.fill(published)
        await delivery.select_option("published")
        await ledger.select_option("matched")
        await expect(page.get_by_role("row").filter(has_text=published).get_by_text("One match", exact=True)).to_be_visible()

        await page.add_script_tag(path=str(axe))
        violations = await page.evaluate("""async () => (await axe.run(
          {runOnly:{type:"tag",values:["wcag2a","wcag2aa","wcag21a","wcag21aa"]}}
        )).violations""")
        assert not violations, [(v["id"], len(v["nodes"])) for v in violations]

        await order_field.fill("bad id")
        await expect(page.get_by_role("alert")).to_contain_text("up to 80")
        await page.get_by_role("button", name="Clear filters").click()
        await expect(page.get_by_role("table")).to_be_visible()
        before_next = await page.get_by_role("rowheader").all_inner_texts()
        await page.get_by_role("button", name="Next page").click()
        await expect(page.get_by_role("button", name="First page")).to_be_visible()
        assert not set(before_next) & set(await page.get_by_role("rowheader").all_inner_texts())

        await delayed_response(page, order_field, queued, published)
        await delayed_response(page, order_field, received, queued, older_error=True)

        async def fail_current(route):
            await route.fulfill(status=503)

        await page.route("**/api/reconciliation/orders?*", fail_current)
        await order_field.fill(mismatch)
        await expect(page.get_by_role("alert")).to_have_text("Orders could not be loaded. Use Refresh to try again.")
        await page.unroute("**/api/reconciliation/orders?*", fail_current)
        await page.get_by_role("button", name="Refresh").click()
        await expect(page.get_by_role("rowheader", name=mismatch, exact=True)).to_be_visible()
        assert not errors, errors

        return dict(filters_verified=["exact ID", "delivery", "ledger match", "combined filters", "empty results"],
                    page_size=50, keyboard_verified=["skip link", "focus order", "input and select with keyboard"],
                    delayed_success_discarded=True, delayed_error_discarded=True, retry_after_error=True,
                    write_route_rejected=True, invalid_filter_rejected=True, axe_violations=0,
                    viewport="390x844", api="Spring Boot with PostgreSQL")


async def main():
    axe = Path("reconciliation-console/node_modules/axe-core/axe.min.js").resolve()
    if not axe.is_file():
        parser.error("Run npm ci in reconciliation-console before running the browser audit")
    if os.environ.get("RECONCILIATION_RELAY_INITIAL_DELAY") is None:
        parser.error("Set RECONCILIATION_RELAY_INITIAL_DELAY=PT5M before starting the fixture stack")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=args.channel)
        try:
            print(json.dumps(await test(browser, axe), indent=2))
        finally:
            await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
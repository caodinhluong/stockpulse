import { expect, test } from "@playwright/test";

test.describe.serial("StockPulse Full-Stack Supply Chain Console (Real Chromium + FastAPI + TimescaleDB)", () => {
  test("1. RBAC AuthGate enforcement: VIEWER read-only vs SUPPLY_ADMIN + LIVE SSE", async ({
    page,
  }) => {
    await page.goto("/");

    // Login as read-only VIEWER
    await page.getByTestId("demo-login-viewer").click();
    await expect(page.getByTestId("active-role")).toHaveText("VIEWER");
    await expect(page.getByTestId("sse-status")).toContainText("LIVE SSE");

    // VIEWER sees read-only notice on forecast tab & cannot commit POs on optimizer tab
    await expect(page.getByTestId("viewer-readonly-notice")).toBeVisible();
    await page.getByTestId("tab-optimizer").click();
    await expect(page.getByTestId("btn-commit-po")).toHaveCount(0);

    // Switch role to SUPPLY_ADMIN
    await page.getByTestId("logout-btn").click();
    await page.getByTestId("demo-login-admin").click();
    await expect(page.getByTestId("active-role")).toHaveText("SUPPLY_ADMIN");
    await expect(page.getByTestId("sse-status")).toContainText("LIVE SSE");
  });

  test("2. POS sales hypertable ingest, optimizer PO commit, CFO approve, & row-locked goods receipt", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("demo-login-admin").click();
    await expect(page.getByTestId("active-role")).toHaveText("SUPPLY_ADMIN");

    // Select SKU-AC-005 explicitly & ingest daily POS sale into TimescaleDB hypertable
    await page.getByTestId("sku-card-SKU-AC-005").click();
    await expect(page.getByTestId("selected-sku-code")).toHaveText("SKU-AC-005");
    await expect(page.getByTestId("input-sale-units")).toBeVisible();
    await page.getByTestId("input-sale-units").fill("10");
    await page.getByTestId("btn-log-sale").click();
    await expect(page.getByTestId("status-banner")).toContainText("Saved 10 sold");

    // Optimizer tab -> 1-click commit PO(s) -> auto-switches to PO Pipeline
    await page.getByTestId("tab-optimizer").click();
    await page.locator('input[type="range"]').fill("2500"); // Enough for the whole plan
    await expect(page.getByText("2500M ₫")).toBeVisible();
    await expect(page.getByTestId("btn-commit-po")).toBeVisible();
    await page.getByTestId("btn-commit-po").click();
    await expect(page.getByTestId("po-pipeline-list")).toBeVisible();
    await expect(page.getByTestId("status-banner")).toContainText("Committed");

    // The plan is on order now, so it is not offered a second time
    await page.getByTestId("tab-optimizer").click();
    await expect(page.getByText("0.0% budget utilized").or(page.getByText("0% budget utilized"))).toBeVisible();
    await expect(page.getByTestId("btn-commit-po")).toHaveCount(0);
    await page.getByTestId("tab-orders").click();

    // This month's budget does not cover PO-2026-0002 (33M on top of the 44.8M already approved)
    await expect(page.getByTestId("po-status-PO-2026-0002")).toHaveText("SUBMITTED");
    await page.getByTestId("input-budget-millions").fill("50");
    await page.getByTestId("btn-set-budget").click();
    await expect(page.getByTestId("budget-months")).toContainText("44.8M ₫ approved of 50.0M ₫, 5.2M ₫ left");
    // Clicking once more does not take the limit away
    await page.getByTestId("btn-set-budget").click();
    await expect(page.getByTestId("budget-months")).toContainText("of 50.0M ₫");
    await page.getByTestId("btn-approve-PO-2026-0002").click();
    await expect(page.getByTestId("status-banner")).toContainText("only 5,200,000 VND of the 50,000,000 VND budget");
    await expect(page.getByTestId("po-status-PO-2026-0002")).toHaveText("SUBMITTED");

    // With more budget it can be approved
    await page.getByTestId("input-budget-millions").fill("100");
    await page.getByTestId("btn-set-budget").click();
    await expect(page.getByTestId("budget-months")).toContainText("55.2M ₫ left");
    await page.getByTestId("btn-approve-PO-2026-0002").click();
    await expect(page.getByTestId("po-status-PO-2026-0002")).toHaveText("APPROVED");

    // It gets the usual lead time (14 days); the supplier then confirms the day after tomorrow
    const arrival = page.getByTestId("input-arrival-PO-2026-0002");
    const today = (await arrival.getAttribute("min"))!;
    const inDays = (n: number) => new Date(Date.parse(today) + n * 86_400_000).toISOString().slice(0, 10);
    await expect(arrival).toHaveValue(inDays(14));
    await arrival.fill(inDays(2));
    await page.getByTestId("btn-arrival-PO-2026-0002").click();
    await expect(page.getByTestId("status-banner")).toContainText(`now expected on ${inDays(2)}`);
    await expect(page.getByTestId("po-arrival-PO-2026-0002")).toHaveText(`Expected ${inDays(2)}`);
    await page.getByTestId("tab-forecast").click();
    await expect(page.getByTestId("sku-delivery-SKU-HM-003")).toHaveText(`Next delivery ${inDays(2)} (+20)`);
    await page.getByTestId("tab-orders").click();

    // Receive seeded APPROVED PO-2026-0001 in two deliveries (15 and 25 units into SKU-PC-004: 320 -> 360)
    await expect(page.getByTestId("po-status-PO-2026-0001")).toHaveText("APPROVED");
    await page.getByTestId("btn-partial-PO-2026-0001").click();
    await expect(page.getByTestId("input-received-SKU-PC-004")).toHaveValue("40");
    await page.getByTestId("input-received-SKU-PC-004").fill("15");
    await page.getByTestId("btn-save-delivery-PO-2026-0001").click();
    await expect(page.getByTestId("status-banner")).toContainText("+15 units moved from on-order to on-hand, 25 still to come");
    await expect(page.getByTestId("po-status-PO-2026-0001")).toHaveText("PARTIALLY RECEIVED");
    await expect(page.getByTestId("po-line-PO-2026-0001-SKU-PC-004")).toContainText("15 arrived");
    await page.getByTestId("btn-receive-PO-2026-0001").click();
    await expect(page.getByTestId("po-status-PO-2026-0001")).toHaveText("RECEIVED");

    // Verify SKU-PC-004 on-hand incremented to 360 on forecast tab
    await page.getByTestId("tab-forecast").click();
    await expect(page.getByTestId("sku-stock-SKU-PC-004")).toContainText("On-hand 360");

    // The ledger shows both deliveries, and a count corrects the stock
    await page.getByTestId("sku-card-SKU-PC-004").click();
    const newest = page.getByTestId("ledger-table").locator("tbody tr").first();
    await expect(newest).toContainText("+25 → 360");
    await page.getByTestId("input-counted").fill("358");
    await page.getByTestId("input-count-reason").fill("Two damaged");
    await page.getByTestId("btn-count").click();
    await expect(page.getByTestId("status-banner")).toContainText("SKU-PC-004 has 358 on hand (-2)");
    await expect(newest).toContainText("Counted Two damaged");
    await expect(page.getByTestId("ledger-table")).toContainText("Received PO-2026-0001");
    await expect(newest).toContainText("-2 → 358");
    await expect(page.getByTestId("sku-stock-SKU-PC-004")).toContainText("On-hand 358");
  });

  test("3. What-If Supply Shock Simulator & Governance Audit Trail verification", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("demo-login-admin").click();
    await expect(page.getByTestId("active-role")).toHaveText("SUPPLY_ADMIN");

    await page.getByTestId("tab-simulator").click();
    await page.getByTestId("btn-run-shock").click();

    await expect(page.getByTestId("shock-result-panel")).toBeVisible();
    const cashDelta = await page.getByTestId("shock-cash-delta").textContent();
    expect((cashDelta ?? "").trim().length).toBeGreaterThan(2);

    await expect(page.getByTestId("stock-check")).toContainText("agree for all 12 SKUs");

    // Governance audit trail records mutations from Journey 2
    const auditText = await page.getByTestId("audit-log-list").textContent();
    expect(auditText).toContain("SALES_INGESTED");
    expect(auditText).toContain("PO_COMMITTED");
    expect(auditText).toContain("PO_APPROVED");
    expect(auditText).toContain("PO_RECEIVED");
  });

  test("4. Repeating a commit that got no answer does not order twice, and an expired session returns to sign-in", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByTestId("demo-login-admin").click();
    await expect(page.getByTestId("active-role")).toHaveText("SUPPLY_ADMIN");

    // Free some SKUs to order again: reject one of the orders made before, with a reason
    await page.getByTestId("tab-orders").click();
    await page.locator('[data-testid^="btn-reject-PO-"]').first().click();
    await page.locator('[data-testid^="input-reason-PO-"]').fill("Ordered too much");
    await page.locator('[data-testid^="btn-confirm-PO-"]').click();
    await expect(page.getByTestId("status-banner")).toContainText("Rejected PO-");
    await expect(page.locator('[data-testid^="po-closed-PO-"]').first()).toContainText("admin@stockpulse.dev: Ordered too much");

    // The server handles the first attempt, but its answer never arrives
    const keys: string[] = [];
    const orders: string[] = [];
    await page.route("**/v1/po/commit", async (route) => {
      keys.push(route.request().headers()["idempotency-key"] ?? "");
      const response = await route.fetch();
      orders.push((await response.json()).purchase_orders[0].po_code);
      if (keys.length === 1) await route.abort();
      else await route.fulfill({ response });
    });
    await page.getByTestId("tab-optimizer").click();
    await expect(page.getByTestId("btn-commit-po")).toBeVisible();
    await page.getByTestId("btn-commit-po").click();
    await expect.poll(() => keys.length).toBe(1);
    // The plan has moved on by now, but the only thing offered is to settle the first attempt
    await expect(page.getByTestId("commit-unanswered")).toBeVisible();
    await expect(page.getByTestId("btn-commit-po")).toHaveCount(0);
    await page.getByTestId("btn-resend-po").click();
    await expect.poll(() => keys.length).toBe(2);
    expect(keys[0]).toMatch(/^[0-9a-f]{32}$/);
    expect(keys[1]).toBe(keys[0]);
    await expect.poll(() => orders.length).toBe(2);
    expect(orders[1]).toBe(orders[0]);
    await expect(page.getByTestId("status-banner")).toContainText("Committed");

    await expect(page.getByTestId("po-pipeline-list")).toBeVisible();

    // A page left open past midnight does not write today's sales over yesterday's
    await page.getByTestId("tab-forecast").click();
    let saved = 0;
    await page.route("**/v1/sales/ingest", (route) => (saved++, route.continue()));
    await page.route("**/health", (route) => route.fulfill({ json: { demo_mode: true, business_date: "2099-01-01" } }));
    await page.getByTestId("btn-log-sale").click();
    await expect(page.getByTestId("status-banner")).toContainText("It is now 2099-01-01");
    expect(saved).toBe(0);
    await page.unroute("**/health");

    // No token in any address, and a refused one leads back to the sign-in screen
    const urls: string[] = [];
    page.on("request", (request) => urls.push(request.url()));
    await page.reload();
    await expect(page.getByTestId("sse-status")).toContainText("LIVE SSE");
    await expect(page.getByTestId("sku-card-SKU-AC-005")).toBeVisible();
    expect(urls.filter((url) => url.includes("token="))).toEqual([]);
    await page.evaluate(() => {
      const key = "stockpulse_v2_session";
      const saved = JSON.parse(localStorage.getItem(key)!);
      localStorage.setItem(key, JSON.stringify({ ...saved, token: "a.b.c" }));
    });
    await page.getByTestId("sku-card-SKU-AC-005").click();
    await expect(page.getByTestId("login-submit")).toBeVisible();
  });
});

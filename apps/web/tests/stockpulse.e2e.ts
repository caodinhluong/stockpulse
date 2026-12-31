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

    // Approve seeded SUBMITTED PO-2026-0002
    await expect(page.getByTestId("po-status-PO-2026-0002")).toHaveText("SUBMITTED");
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

    // Receive seeded APPROVED PO-2026-0001 (+40 units into SKU-PC-004: 320 -> 360)
    await expect(page.getByTestId("po-status-PO-2026-0001")).toHaveText("APPROVED");
    await page.getByTestId("btn-receive-PO-2026-0001").click();
    await expect(page.getByTestId("po-status-PO-2026-0001")).toHaveText("RECEIVED");

    // Verify SKU-PC-004 on-hand incremented to 360 on forecast tab
    await page.getByTestId("tab-forecast").click();
    await expect(page.getByTestId("sku-stock-SKU-PC-004")).toContainText("On-hand 360");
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

    // Free some SKUs to order again: cancel one of the orders made before
    await page.getByTestId("tab-orders").click();
    await page.locator('[data-testid^="btn-cancel-PO-"]').first().click();
    await expect(page.getByTestId("status-banner")).toContainText("Cancelled");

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
